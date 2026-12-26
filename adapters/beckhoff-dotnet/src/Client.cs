// SPDX-License-Identifier: MIT
using System.Net;
using System.Net.Sockets;
using System.Text.Json;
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
        if (args is ["identify" or "add-route", ..]) return Fail(args[0], 3, "unsupported", null, "the adapter does not offer the operations on UDP");
        if (args.Length == 0 || !Program.Operations.Contains(args[0])) throw new UsageException("unknown operation");
        var op = args[0];
        string[] own = op switch
        {
            "read" => ["symbol", "length"],
            "write" or "notify" => ["symbol", "data"],
            "read-raw" => ["index-group", "index-offset", "length"],
            "write-raw" => ["index-group", "index-offset", "data"],
            "read-value" => ["symbol"],
            "call" => ["symbol", "method", "arguments"],
            "sum-read" or "sum-write" or "sum-read-write" => ["items"],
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
            case "call":
            {
                var (symbol, method, arguments) = (flags.Need("symbol"), flags.Need("method"), flags.Object("arguments"));
                return c => Call(c, symbol, method, arguments);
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
                var items = Items(flags, i => i is [var g, var o, var l] ? new IgIoSumReadEntry(Number(g), Number(o), Length(l)) : null);
                return c =>
                {
                    // No fallback to single reads: the sum command is what is tested.
                    var sum = new SumRead(c, items, SumCommandErrorStrategy.Relaxed, SumFallbackMode.Sum);
                    return new { items = Blocks(sum, sum.ReadRaw()) };
                };
            }
            case "sum-write":
            {
                var items = Items(flags, i => i is [var g, var o, var d] ? (Group: Number(g), Offset: Number(o), Data: Bytes(d)) : ((uint Group, uint Offset, byte[] Data)?)null);
                return c =>
                {
                    var entries = items.Select(i => (SumDataEntry)new IgIoSumWriteEntry(i!.Value.Group, i.Value.Offset, i.Value.Data.Length)).ToList();
                    var sum = new SumWrite(c, entries, SumAccessMode.IndexGroupIndexOffset, SumCommandErrorStrategy.Relaxed, SumFallbackMode.Sum);
                    var write = sum.WriteRaw(items.SelectMany(i => i!.Value.Data).ToArray());
                    write.ThrowOnError();
                    if (!sum.ExecutedAsSum) throw new InvalidOperationException("not executed as a sum command");
                    return new { items = write.SubErrors!.Select(e => new { adsError = (uint)e }).ToArray() };
                };
            }
            case "sum-read-write":
            {
                var items = Items(flags, i => i is [var g, var o, var l, var d] ? (Group: Number(g), Offset: Number(o), Length: Length(l), Data: Bytes(d)) : ((uint Group, uint Offset, int Length, byte[] Data)?)null);
                return c =>
                {
                    var entries = items.Select(i => (SumDataEntry)new IgIoSumEntry(i!.Value.Group, i.Value.Offset, i.Value.Length, i.Value.Data.Length)).ToList();
                    var sum = new SumReadWrite(c, entries, SumAccessMode.IndexGroupIndexOffset, SumCommandErrorStrategy.Relaxed, SumFallbackMode.Sum);
                    return new { items = Blocks(sum, sum.ReadWriteRaw(items.SelectMany(i => i!.Value.Data).ToArray())) };
                };
            }
            default: throw new UsageException("unknown operation");
        }
    }

    /// <summary>The items of a sum command; <paramref name="parse"/> gives null for another number of parts.</summary>
    static List<T> Items<T>(Flags flags, Func<string[], T?> parse) =>
        flags.Need("items").Split(',').Select(i => parse(i.Split(':')) ?? throw new UsageException($"--items: {i} has the wrong form")).ToList();

    static uint Number(string s) => Flags.ParseNumber(s) ?? throw new UsageException($"--items: {s} is not a number");
    static int Length(string s) => Number(s) is > 0 and <= 1 << 20 and var n ? (int)n : throw new UsageException($"--items: {s} is not a length");
    static byte[] Bytes(string s)
    {
        try { return s.Length > 0 ? Convert.FromHexString(s) : throw new FormatException(); }
        catch (FormatException) { throw new UsageException($"--items: {s} is not hex"); }
    }

    static object[] Blocks(SumCommandBase sum, ResultSumReadRaw read)
    {
        read.ThrowOnError();
        if (!sum.ExecutedAsSum) throw new InvalidOperationException("not executed as a sum command");
        // An item that failed has no data; what the package keeps for it is not the device's.
        return read.SubErrors!.Select((e, i) => (object)new { adsError = (uint)e, data = e == 0 ? Hex(read.ReadBlocks![i]) : "" }).ToArray();
    }

    static ISymbolCollection<ISymbol> Symbols(AdsClient client) =>
        SymbolLoaderFactory.Create(client, new SymbolLoaderSettings(SymbolsLoadMode.Flat, ValueAccessMode.SymbolicByHandle)).Symbols;

    /// <summary>
    /// Calls a method. The package reads its declaration from the device, and
    /// puts the arguments together and takes the result apart. It takes and
    /// gives a structure as bytes, which are converted here.
    /// </summary>
    static object Call(AdsClient client, string symbol, string name, JsonElement arguments)
    {
        var instance = (IRpcCallableInstance)Symbols(client)[symbol];
        var method = instance.RpcMethods[name];
        var inputs = method.Parameters.Where(p => p.ParameterFlags.HasFlag(MethodParamFlags.In)).ToList();
        if (arguments.EnumerateObject().Count() != inputs.Count) throw new InvalidOperationException($"{name} has {inputs.Count} inputs");
        // InvokeRpcMethod has the ADS error only in the text of its exception.
        var sent = inputs.Select(p => Argument(p.TypeName, client, arguments.GetProperty(p.Name))).ToArray();
        ((AdsErrorCode)instance.TryInvokeRpcMethod(method.Name, sent, out var outputs, out var result)).ThrowOnError();
        var names = method.Parameters.Where(p => p.ParameterFlags.HasFlag(MethodParamFlags.Out)).ToList();
        return new
        {
            returnValue = method.IsVoid() ? null : Shown(method.ReturnType, client, result),
            outputs = names.Select((p, i) => (p.Name, Value: Shown(p.TypeName, client, outputs![i]))).ToDictionary(o => o.Name, o => o.Value),
        };
    }

    static IDataType TypeOf(string name, AdsClient client) =>
        SymbolLoaderFactory.Create(client, new SymbolLoaderSettings(SymbolsLoadMode.Flat, ValueAccessMode.SymbolicByHandle)).DataTypes[name];

    static object Argument(string type, AdsClient client, JsonElement v)
    {
        // A device need not list elementary types and strings in its type table.
        if (v.ValueKind == JsonValueKind.String) return v.GetString()!;
        if (Fixture.Primitives.TryGetValue(type, out var net)) return v.Deserialize(net)!;
        switch (TypeOf(type, client))
        {
            case IStructType s:
                var data = new byte[s.ByteSize];
                Encode(s, v, data);
                return data;
            default: throw new InvalidDataException($"no conversion for {type}");
        }
    }

    static void Encode(IDataType type, JsonElement v, Span<byte> to)
    {
        switch (type)
        {
            case IStructType s:
                foreach (var m in s.Members) Encode(m.DataType!, v.GetProperty(m.InstanceName), to.Slice(m.Offset, m.ByteSize));
                break;
            case IArrayType a:
                var size = a.ElementType!.ByteSize;
                if (v.GetArrayLength() * size != to.Length) throw new InvalidDataException($"{type.Name}: wrong number of elements");
                foreach (var (e, i) in v.EnumerateArray().Select((e, i) => (e, i))) Encode(a.ElementType, e, to.Slice(i * size, size));
                break;
            default: Fixture.EncodePrimitive(type.Name, v, to); break;
        }
    }

    static object? Shown(string type, AdsClient client, object? value) =>
        value is byte[] data && TypeOf(type, client) is IStructType s ? Decode(s, data) : value;

    static object Decode(IDataType type, ReadOnlyMemory<byte> data) => type switch
    {
        IStructType s => s.Members.ToDictionary(m => m.InstanceName, m => Decode(m.DataType!, data.Slice(m.Offset, m.ByteSize))),
        IArrayType a => Enumerable.Range(0, data.Length / a.ElementType!.ByteSize).Select(i => Decode(a.ElementType, data.Slice(i * a.ElementType.ByteSize, a.ElementType.ByteSize))).ToArray(),
        _ => Fixture.DecodePrimitive(type.Name, data.Span),
    };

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
