// SPDX-License-Identifier: MIT
using System.Net;
using System.Net.Sockets;
using Microsoft.Extensions.Logging.Abstractions;
using TwinCAT;
using TwinCAT.Ads;
using TwinCAT.Ads.SumCommand;
using TwinCAT.Ads.TcpRouter;
using TwinCAT.Ads.TypeSystem;
using TwinCAT.TypeSystem;
using TwinCAT.ValueAccess;

namespace AdsInterop;

static class ClientCommand
{
    public static async Task<int> Run(string[] args)
    {
        if (args.Length == 0 || !Program.Operations.Contains(args[0])) throw new UsageException("unknown operation");
        var op = args[0];
        string[] own = op switch
        {
            "read" => ["symbol", "length"],
            "write" or "notify" => ["symbol", "data"],
            "read-raw" => ["index-group", "index-offset", "length"],
            "write-raw" => ["index-group", "index-offset", "data"],
            "read-value" => ["symbol"],
            "sum-read" => ["items"],
            _ => [],
        };
        var flags = new Flags(args.Skip(1), [.. own, "host", "port", "target-netid", "target-port", "local-netid", "timeout-ms"]);
        var host = flags.Need("host");
        var port = (int)flags.Number("port", 48898, 1, 65535);
        var target = new AmsAddress(AmsNetId.Parse(flags.NetId("target-netid")), (int)flags.Number("target-port", null, 1, 65535));
        var local = flags.NetId("local-netid");
        var timeout = (int)flags.Number("timeout-ms", 5000, 1, 600000);
        var run = Parse(op, flags, timeout);

        IPAddress address;
        using (var limit = new CancellationTokenSource(timeout))
        {
            try { address = (await Dns.GetHostAddressesAsync(host, AddressFamily.InterNetwork, limit.Token))[0]; }
            catch (Exception e) when (e is SocketException or OperationCanceledException or IndexOutOfRangeException)
            {
                return Fail(op, 6, "connect-failed", null, e.Message);
            }
        }

        using var stop = new CancellationTokenSource();
        var configuration = Program.RouterConfiguration(local, port, [(target.NetId.ToString(), address)]);
        var router = new AmsTcpIpRouter(configuration, NullLoggerFactory.Instance);
        var routing = router.StartAsync(stop.Token);
        while (!router.IsRunning && !routing.IsCompleted) await Task.Delay(10);
        try
        {
            using var client = new AdsClient(null, new AdsClientSettings(timeout), configuration, NullLoggerFactory.Instance);
            client.Connect(target);
            var result = run(client);
            Program.Print(new { schemaVersion = "1.0", adapter = Program.Adapter, operation = op, ok = true, result, error = (object?)null });
            return 0;
        }
        catch (AdsErrorException e)
        {
            if (Unreachable(address, port, timeout) is { } reason) return Fail(op, 6, "connect-failed", null, reason);
            return e.ErrorCode switch
            {
                AdsErrorCode.ClientSyncTimeOut => Fail(op, 4, "timeout", null, e.Message),
                _ => Fail(op, 1, "ads-error", (uint)e.ErrorCode, e.Message),
            };
        }
        catch (TimeoutException e) { return Fail(op, 4, "timeout", null, e.Message); }
        catch (Exception e) { return Fail(op, 5, "protocol-error", null, $"{e.GetType().Name}: {e.Message}"); }
        finally { stop.Cancel(); }
    }

    /// <summary>
    /// Why TCP does not connect, or null when it does: the router connects by
    /// itself and hides it. Asked after a failure and never before: a router
    /// keeps one connection for each address, so another connection would
    /// break the one in use.
    /// </summary>
    static string? Unreachable(IPAddress address, int port, int timeout)
    {
        try
        {
            using var probe = new TcpClient();
            return probe.ConnectAsync(address, port).Wait(timeout) ? null : "connect timed out";
        }
        catch (AggregateException e) { return e.InnerException!.Message; }
    }

    static int Fail(string op, int exit, string code, uint? adsError, string message)
    {
        Program.Print(new { schemaVersion = "1.0", adapter = Program.Adapter, operation = op, ok = false, result = (object?)null, error = new { code, adsError, message } });
        return exit;
    }

    static string Hex(ReadOnlyMemory<byte> data) => Convert.ToHexStringLower(data.Span);

    /// <summary>Reads every flag of the operation first, so that a usage error sends nothing.</summary>
    static Func<AdsClient, object> Parse(string op, Flags flags, int timeout)
    {
        switch (op)
        {
            case "device-info":
                return c =>
                {
                    var i = c.ReadDeviceInfo();
                    return new { name = i.Name, version = new { major = i.Version.Version, minor = i.Version.Revision, build = i.Version.Build } };
                };
            case "state": return c => { var s = c.ReadState(); return new { adsState = (int)s.AdsState, deviceState = s.DeviceState }; };
            case "read":
            {
                var (symbol, length) = (flags.Need("symbol"), flags.Number("length", null, 1, 1 << 20));
                return c =>
                {
                    var handle = c.CreateVariableHandle(symbol);
                    var read = c.ReadAsResult(handle, (int)length);
                    read.ThrowOnError();
                    c.DeleteVariableHandle(handle);
                    return new { data = Hex(read.Data) };
                };
            }
            case "write":
            {
                var (symbol, data) = (flags.Need("symbol"), flags.Hex("data"));
                return c =>
                {
                    var handle = c.CreateVariableHandle(symbol);
                    c.Write(handle, data);
                    c.DeleteVariableHandle(handle);
                    return new { };
                };
            }
            case "read-raw":
            {
                var (group, offset, length) = (flags.Number("index-group"), flags.Number("index-offset"), flags.Number("length", null, 1, 1 << 20));
                return c =>
                {
                    var read = c.ReadAsResult(group, offset, (int)length);
                    read.ThrowOnError();
                    return new { data = Hex(read.Data) };
                };
            }
            case "write-raw":
            {
                var (group, offset, data) = (flags.Number("index-group"), flags.Number("index-offset"), flags.Hex("data"));
                return c => { c.Write(group, offset, data); return new { }; };
            }
            case "read-value":
            {
                var name = flags.Need("symbol");
                return c => new { value = Value(Symbols(c)[name]) };
            }
            case "symbols":
                return c => new
                {
                    symbols = Symbols(c).Select(s => new
                    {
                        name = s.InstancePath, type = s.TypeName, size = s.ByteSize,
                        indexGroup = ((IProcessImageAddress)s).IndexGroup, indexOffset = ((IProcessImageAddress)s).IndexOffset,
                    }).ToArray(),
                };
            case "notify":
            {
                var (symbol, data) = (flags.Need("symbol"), flags.Hex("data"));
                return c =>
                {
                    var samples = new List<string>();
                    using var arrived = new SemaphoreSlim(0);
                    c.AdsNotification += (_, e) => { lock (samples) samples.Add(Hex(e.Data)); arrived.Release(); };
                    var handle = c.AddDeviceNotification(symbol, data.Length, new NotificationSettings(AdsTransMode.OnChange, 50, 0), null);
                    if (!arrived.Wait(timeout)) throw new TimeoutException("no first notification");
                    var variable = c.CreateVariableHandle(symbol);
                    c.Write(variable, data);
                    if (!arrived.Wait(timeout)) throw new TimeoutException("no notification of the change");
                    c.DeleteDeviceNotification(handle);
                    lock (samples) return new { samples = samples.ToArray() };
                };
            }
            case "sum-read":
            {
                var items = flags.Need("items").Split(',').Select(i =>
                    i.Split(':').Select(Flags.ParseNumber).ToArray() is [{ } g, { } o, { } l] && l is > 0 and <= 1 << 20
                        ? new IgIoSumReadEntry(g, o, (int)l) : throw new UsageException($"--items: {i} is not GROUP:OFFSET:LENGTH")).ToList();
                return c =>
                {
                    // No fallback to single reads: the sum command is what is tested.
                    var sum = new SumRead(c, items, SumCommandErrorStrategy.Relaxed, SumFallbackMode.Sum);
                    var read = sum.ReadRaw();
                    read.ThrowOnError();
                    if (!sum.ExecutedAsSum) throw new InvalidOperationException("not executed as a sum command");
                    return new { items = read.ReadBlocks!.Select((d, i) => new { adsError = (uint)read.SubErrors![i], data = Hex(d) }).ToArray() };
                };
            }
            default: throw new UsageException("unknown operation");
        }
    }

    static ISymbolCollection<ISymbol> Symbols(AdsClient client) =>
        SymbolLoaderFactory.Create(client, new SymbolLoaderSettings(SymbolsLoadMode.Flat, ValueAccessMode.SymbolicByHandle)).Symbols;

    /// <summary>The value as the package decodes it; members and elements are read one by one.</summary>
    static object? Value(ISymbol symbol)
    {
        switch (symbol)
        {
            case IStructInstance s: return s.MemberInstances.ToDictionary(m => m.InstanceName, Value);
            case IArrayInstance a: return a.Elements.Select(Value).ToArray();
        }
        var value = ((IValueSymbol)symbol).ReadValue();
        return value is IEnumValue e ? e.Value : value;
    }
}
