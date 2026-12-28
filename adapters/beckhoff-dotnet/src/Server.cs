// SPDX-License-Identifier: MIT
using System.Net;
using System.Runtime.InteropServices;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Logging.Abstractions;
using TwinCAT.Ads;
using TwinCAT.Ads.Server;
using TwinCAT.Ads.Server.TypeSystem;
using TwinCAT.Ads.TcpRouter;
using TwinCAT.Ads.TypeSystem;
using TwinCAT.TypeSystem;

namespace AdsInterop;

/// <summary>
/// The package's symbolic server with the symbols of a fixture. The package
/// does the protocol: symbol and type upload, handles, access by address and
/// notifications. This class only keeps the bytes of the values.
/// </summary>
sealed class FixtureServer(Fixture fixture, IConfiguration configuration, ushort? port = null)
    : AdsSymbolicServer(port ?? fixture.AdsPort, fixture.DeviceName, configuration, NullLoggerFactory.Instance)
{
    readonly Dictionary<string, byte[]> _values = fixture.Symbols.ToDictionary(s => s.Name, s => s.Data, StringComparer.OrdinalIgnoreCase);
    readonly Lock _lock = new();
    TransactionProgram? _program;
    StateInfo _state = new((AdsState)fixture.AdsState, fixture.DeviceState);

    /// <summary>Starts the program of the fixture, if it has one, until the end of <paramref name="stop"/>.</summary>
    public void StartProgram(CancellationToken stop)
    {
        foreach (var (type, definition) in fixture.Programs) _program = new TransactionProgram(type, definition, fixture, _values, _lock);
        if (_program is { } program) _ = Task.Run(() => program.Run(stop), CancellationToken.None);
    }

    // The package answers what the application returns, always. A lost answer
    // needs the step before that: the request is carried out, and nothing is sent.
    // The package marks it obsolete, and has no other place for this.
#pragma warning disable CS0672, CS0618
    protected override async Task<AdsErrorCode> ReadWriteIndicationAsync(AmsAddress sender, uint invokeId, uint indexGroup, uint indexOffset, int readLength, ReadOnlyMemory<byte> writeData, CancellationToken cancel)
    {
        if (_program is not { } program || !program.LosesAnswer(indexGroup)) return await base.ReadWriteIndicationAsync(sender, invokeId, indexGroup, indexOffset, readLength, writeData, cancel);
        await OnReadWriteAsync(sender, invokeId, indexGroup, indexOffset, readLength, writeData, cancel);
        return AdsErrorCode.NoError;
    }
#pragma warning restore CS0672, CS0618

    protected override void OnCreateSymbols()
    {
        var area = new DataArea("Main", 0x4020, 0, 0x10000);
        foreach (var type in fixture.Types.Values) symbolFactory!.AddType(type);
        symbolFactory!.AddDataArea(area);
        foreach (var s in fixture.Symbols) symbolFactory.AddSymbol(s.Name, s.Type, area);
    }

    protected override Task<ResultReadDeviceState> OnReadDeviceStateAsync(AmsAddress sender, uint invokeId, CancellationToken cancel) =>
        Task.FromResult(ResultReadDeviceState.CreateSuccess(_state));

    // The package reads the request and sends the answer; that a device takes the
    // state it is told is up to the application, and this one does.
    protected override Task<ResultAds> OnWriteControlAsync(AmsAddress sender, uint invokeId, AdsState adsState, ushort deviceState, ReadOnlyMemory<byte> data, CancellationToken cancel)
    {
        _state = new StateInfo(adsState, deviceState);
        return Task.FromResult(ResultAds.CreateSuccess());
    }

    // Marked obsolete upstream, with no other way to answer a version of choice.
#pragma warning disable CS0672
    protected override Task<AdsErrorCode> ReadDeviceInfoIndicationAsync(AmsAddress sender, uint invokeId, CancellationToken cancel) =>
        ReadDeviceInfoResponseAsync(sender, invokeId, AdsErrorCode.NoError, fixture.DeviceName, fixture.DeviceVersion, cancel);
#pragma warning restore CS0672

    /// <summary>The stored bytes a symbol covers: a part of its root's for a member or an element.</summary>
    Span<byte> Locate(ISymbol symbol)
    {
        var root = symbol;
        while (!_values.ContainsKey(root.InstancePath)) root = root.Parent ?? throw new KeyNotFoundException(symbol.InstancePath);
        var start = ((IProcessImageAddress)symbol).IndexOffset - ((IProcessImageAddress)root).IndexOffset;
        return _values[root.InstancePath].AsSpan((int)start, symbol.ByteSize);
    }

    protected override AdsErrorCode OnReadRawValue(ISymbol symbol, Span<byte> span)
    {
        lock (_lock)
        {
            var data = Locate(symbol);
            // A read by address may ask for less, such as the first member only.
            data[..Math.Min(data.Length, span.Length)].CopyTo(span);
            return AdsErrorCode.NoError;
        }
    }

    // SetValue is what makes the package notify.
    protected override AdsErrorCode OnWriteRawValue(ISymbol symbol, ReadOnlySpan<byte> span) =>
        span.Length <= symbol.ByteSize ? SetValue(symbol, span.ToArray()) : AdsErrorCode.DeviceInvalidSize;

    protected override AdsErrorCode OnSetValue(ISymbol symbol, object value, out bool valueChanged)
    {
        valueChanged = false;
        if (_program is { } program && !program.Writable(symbol.InstancePath)) return AdsErrorCode.DeviceAccessDenied;
        lock (_lock)
        {
            var data = Locate(symbol)[..((byte[])value).Length];
            valueChanged = !data.SequenceEqual((byte[])value);
            ((byte[])value).CopyTo(data);
            _program?.Written(symbol.InstancePath);
            return AdsErrorCode.NoError;
        }
    }

    protected override AdsErrorCode OnGetValue(ISymbol symbol, out object? value)
    {
        lock (_lock) value = Locate(symbol).ToArray();
        return AdsErrorCode.NoError;
    }

    protected override AdsErrorCode OnRpcInvoke(IInterfaceInstance instance, IRpcMethod method, object[] parameters, out object? returnValue)
    {
        try
        {
            if (_program is { } program && program.Type == instance.DataType!.Name)
            {
                returnValue = program.Call(method.Name, parameters);
                return AdsErrorCode.NoError;
            }
            // The package answers 1 for every error of a call, not the one given here.
            return fixture.Call(instance.DataType!.Name, method.Name, parameters, out returnValue) ? AdsErrorCode.NoError : AdsErrorCode.DeviceInvalidData;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine($"call of {method.Name}: {e.GetType().Name}: {e.Message}");
            returnValue = null;
            return AdsErrorCode.DeviceError;
        }
    }
}

static class ServerCommand
{
    const string ReadyFile = "/run/ads-interop/ready";

    public static async Task<int> Run(Flags flags)
    {
        var tls = Tls.Of(flags, incoming: true);
        var port = (int)flags.Number("port", tls == null ? 48898u : 8016, 1, 65535);
        var routes = flags.All("route").Select(ParseRoute).ToList();
        // A certificate of the CA lets a client in. A route would be one without TLS,
        // which the router refuses then.
        if (tls != null) routes.Clear();
        Fixture fixture;
        try { fixture = Fixture.Load(Fixture.PathOf(flags.Get("fixture") ?? "baseline")); }
        catch (Exception e) { Console.Error.WriteLine($"invalid fixture: {e.Message}"); return 2; }

        var program = flags.Get("local-router") is { } at ? LocalRouter.Parse(at) : null;
        if (program != null && (tls != null || routes.Count > 0 || flags.Get("port") != null || flags.Get("local-socket") != null))
            throw new UsageException("--local-router goes with --fixture and --ads-port only: the router has the rest");
        var own = flags.Get("ads-port") == null ? null : (ushort?)flags.Number("ads-port", null, 1, 65535);
        if (own != null && program == null) throw new UsageException("--ads-port goes with --local-router");
        var channel = flags.Get("local-socket") is { } path ? LocalRouter.Parse("unix:" + path) : null;

        var broker = Broker.Of(flags, "port", "route", "tls-cert", "tls-ca", "local-router", "local-socket", "ads-port");

        using var stop = new CancellationTokenSource();
        void Stop(PosixSignalContext c) { c.Cancel = true; stop.Cancel(); }
        using var term = PosixSignalRegistration.Create(PosixSignal.SIGTERM, Stop);
        using var interrupt = PosixSignalRegistration.Create(PosixSignal.SIGINT, Stop);

        if (program != null) return await Registered(fixture, program.Program(), own ?? (ushort)fixture.AdsPort, stop);

        if (broker != null) return await Registered(fixture, broker.Configuration(fixture.NetId), (ushort)fixture.AdsPort, stop);

        var configuration = Program.RouterConfiguration(fixture.NetId, port, routes, tls, channel);
        var router = new AmsTcpIpRouter(configuration, tls == null ? NullLoggerFactory.Instance : new Connections());
        var routing = router.StartAsync(stop.Token);
        var server = new FixtureServer(fixture, configuration);
        var connected = new TaskCompletionSource();
        var service = new SystemService(router, configuration, fixture);
        var ready = new TaskCompletionSource();
        service.ServerConnectionStateChanged += (_, e) => { if (e.State == ServerConnectionState.Connected) ready.TrySetResult(); };
        server.ServerConnectionStateChanged += (_, e) => { if (e.State == ServerConnectionState.Connected) connected.TrySetResult(); };
        try
        {
            while (!router.IsRunning && !routing.IsCompleted) await Task.Delay(20, stop.Token);
            var serving = server.ConnectServerAndWaitAsync(stop.Token);
            await Task.WhenAny(connected.Task, serving, routing);
            if (!connected.Task.IsCompletedSuccessfully)
            {
                Console.Error.WriteLine($"cannot serve: {routing.Exception?.InnerException?.Message ?? serving.Exception?.InnerException?.Message}");
                return 1;
            }
            var system = service.ConnectServerAndWaitAsync(stop.Token);
            await Task.WhenAny(ready.Task, system);
            if (!ready.Task.IsCompletedSuccessfully)
            {
                Console.Error.WriteLine($"cannot serve port 10000: {system.Exception?.InnerException?.Message}");
                return 1;
            }
            server.StartProgram(stop.Token);
            File.WriteAllText(ReadyFile, "");
            Program.Print(new { @event = "ready", adapter = Program.Adapter, fixture = fixture.Name, netId = fixture.NetId, adsPort = fixture.AdsPort, port });
            await Task.WhenAny(serving, system, routing);
        }
        catch (OperationCanceledException) { }
        File.Delete(ReadyFile);
        if (!stop.IsCancellationRequested) { Console.Error.WriteLine("the server stopped by itself"); return 1; }
        Program.Print(new { @event = "stopped" });
        return 0;
    }

    /// <summary>The device alone, as a program at the router of its machine or at an MQTT broker.</summary>
    static async Task<int> Registered(Fixture fixture, IConfiguration configuration, ushort port, CancellationTokenSource stop)
    {
        var server = new FixtureServer(fixture, configuration, port);
        var connected = new TaskCompletionSource();
        server.ServerConnectionStateChanged += (_, e) => { if (e.State == ServerConnectionState.Connected) connected.TrySetResult(); };
        try
        {
            var serving = server.ConnectServerAndWaitAsync(stop.Token);
            await Task.WhenAny(connected.Task, serving);
            if (!connected.Task.IsCompletedSuccessfully)
            {
                Console.Error.WriteLine($"cannot register: {serving.Exception?.InnerException?.Message}");
                return 1;
            }
            server.StartProgram(stop.Token);
            File.WriteAllText(ReadyFile, "");
            Program.Print(new { @event = "ready", adapter = Program.Adapter, fixture = fixture.Name, netId = server.ServerAddress?.NetId.ToString(), adsPort = port, port = (int?)null });
            await serving;
        }
        catch (OperationCanceledException) { }
        File.Delete(ReadyFile);
        if (!stop.IsCancellationRequested) { Console.Error.WriteLine("the server stopped by itself"); return 1; }
        Program.Print(new { @event = "stopped" });
        return 0;
    }

    static (string, IPAddress) ParseRoute(string s) =>
        s.Split('=') is [var id, var ip] && IPAddress.TryParse(ip, out var address)
            ? (Flags.CheckNetId(id), address) : throw new UsageException($"--route {s} is not NETID=IP");
}
