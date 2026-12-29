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
using TwinCAT.PlcOpen;
using TwinCAT.SystemService;
using TwinCAT.TypeSystem;
using TwinCAT.ValueAccess;

namespace AdsInterop;

static class ClientCommand
{
    public static async Task<int> Run(string[] args)
    {
        if (args is ["identify" or "add-route", ..]) return Fail(args[0], 3, "unsupported", null, "the adapter does not offer the operations on UDP");
        if (args is ["file-read" or "file-write" or "file-delete" or "file-list" or "file-append" or "file-rename", ..]) return Fail(args[0], 3, "unsupported", null, "the package has only the numbers of the file services");
        if (args is ["tool" or "log-messages", ..]) return Fail(args[0], 3, "unsupported", null, "the packages have no program of this kind, and no function for the logger");
        if (args is ["switch-route", ..]) return Fail(args[0], 3, "unsupported", null, "the packages have only the number of this service");
#if MQTT
        if (args is ["call" or "system-state" or "sum-read" or "sum-read-ex" or "sum-read-ex2" or "sum-write" or "sum-read-write" or "sum-handles" or "sum-notify", ..])
            return Fail(args[0], 3, "unsupported", null, "not offered over MQTT: the adapter beckhoff-dotnet has it");
#endif
        if (args.Length == 0 || !Program.Operations.Contains(args[0])) throw new UsageException("unknown operation");
        var op = args[0];
        string[] own = op switch
        {
            "read" or "read-by-name" => ["symbol", "length"],
            "write" or "notify" => ["symbol", "data"],
            "read-raw" => ["index-group", "index-offset", "length"],
            "write-raw" => ["index-group", "index-offset", "data"],
            "read-value" or "symbol-info" => ["symbol"],
            "write-value" => ["symbol", "value"],
            "write-control" => ["ads-state", "device-state", "data"],
            "read-write" => ["index-group", "index-offset", "length", "data"],
            "subscribe" => ["symbol", "mode", "cycle-ms", "max-delay-ms", "count", "writes"],
            "sum-handles" => ["symbols"],
            "call" => ["symbol", "method", "arguments"],
            "sum-read" or "sum-read-ex" or "sum-read-ex2" or "sum-write" or "sum-read-write" or "sum-notify" => ["items"],
            _ => [],
        };
        var flags = new Flags(args.Skip(1), [.. own, "host", "port", "target-netid", "target-port", "local-netid", "timeout-ms", "tls-cert", "tls-ca", "tls-fingerprint", "tls-user", "tls-password", "local-router", .. Program.BrokerFlags]);
        if (Broker.Of(flags, "host", "port", "tls-cert", "tls-ca", "tls-fingerprint", "tls-user", "tls-password", "local-router") is { } broker)
        {
            var configured = broker.Configuration(flags.NetId("local-netid"));
            return Direct(op, flags, configured, broker.Unreachable);
        }
        if (flags.Get("local-router") is { } at) return Registered(op, flags, LocalRouter.Parse(at));
        var host = flags.Need("host");
        var tls = Tls.Of(flags, incoming: false);
        var port = (int)flags.Number("port", tls == null ? 48898u : 8016, 1, 65535);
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
        var configuration = Program.RouterConfiguration(local, port, [(target.NetId.ToString(), address)], tls);
        var connections = new Connections();
        var router = new AmsTcpIpRouter(configuration, tls == null ? NullLoggerFactory.Instance : connections);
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
                AdsErrorCode.ClientSyncTimeOut => Fail(op, 4, "timeout", null, Why(e)),
                _ => Fail(op, 1, "ads-error", (uint)e.ErrorCode, Why(e)),
            };
        }
        catch (UnsupportedException e) { return Fail(op, 3, "unsupported", null, e.Message); }
        catch (TimeoutException e) { return Fail(op, 4, "timeout", null, Why(e)); }
        catch (Exception e) { return Fail(op, 5, "protocol-error", null, $"{e.GetType().Name}: {e.Message}"); }
        finally { stop.Cancel(); }

        // With TLS, the router alone knows why there is no connection.
        string Why(Exception e) => connections.Failure is { } reason ? $"{e.Message} Secure ADS: {reason}" : e.Message;
    }

    /// <summary>A program at the router of its machine: the package asks that one for a port.</summary>
    static int Registered(string op, Flags flags, LocalRouter router)
    {
        foreach (var name in new[] { "host", "port", "local-netid", "tls-cert", "tls-ca", "tls-fingerprint", "tls-user", "tls-password" })
            if (flags.Get(name) != null) throw new UsageException($"--local-router does not go with --{name}");
        return Direct(op, flags, router.Program(), _ => null);
    }

    /// <summary>A client without a router of its own. unreachable says why there is no connection, before anything is sent.</summary>
    static int Direct(string op, Flags flags, Microsoft.Extensions.Configuration.IConfiguration configuration, Func<int, string?> unreachable)
    {
        var target = new AmsAddress(AmsNetId.Parse(flags.NetId("target-netid")), (int)flags.Number("target-port", null, 1, 65535));
        var timeout = (int)flags.Number("timeout-ms", 5000, 1, 600000);
        var run = Parse(op, flags, timeout);
        if (unreachable(timeout) is { } reason) return Fail(op, 6, "connect-failed", null, reason);
        try
        {
            var client = new AdsClient(null, new AdsClientSettings(timeout), configuration, NullLoggerFactory.Instance);
            object result;
            try
            {
                client.Connect(target);
                result = run(client);
            }
            finally
            {
                try { client.Dispose(); }
                // The packages 7.0.172 fail like this once there was a subscription, after the operation is done.
                catch (InvalidCastException e) { Console.Error.WriteLine($"dispose: {e.Message}"); }
            }
            Program.Print(new { schemaVersion = "1.0", adapter = Program.Adapter, operation = op, ok = true, result, error = (object?)null });
            return 0;
        }
        catch (AdsErrorException e) when (e.ErrorCode == AdsErrorCode.ClientSyncTimeOut) { return Fail(op, 4, "timeout", null, e.Message); }
        catch (AdsErrorException e) { return Fail(op, 1, "ads-error", (uint)e.ErrorCode, e.Message); }
        catch (UnsupportedException e) { return Fail(op, 3, "unsupported", null, e.Message); }
        catch (TimeoutException e) { return Fail(op, 4, "timeout", null, e.Message); }
        catch (Exception e) when (e is SocketException || e.InnerException is SocketException) { return Fail(op, 6, "connect-failed", null, e.Message); }
        catch (Exception e) { return Fail(op, 5, "protocol-error", null, $"{e.GetType().Name}: {e.Message}"); }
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
            case "write-control":
            {
                var state = new StateInfo((AdsState)flags.Number("ads-state", null, 0, ushort.MaxValue), (ushort)flags.Number("device-state", null, 0, ushort.MaxValue));
                var data = flags.Get("data") == null ? [] : flags.Hex("data");
                return c => { c.WriteControl(state, data); return new { }; };
            }
            case "read-write":
            {
                var (group, offset, length, data) = (flags.Number("index-group"), flags.Number("index-offset"), flags.Number("length", null, 1, 1 << 20), flags.Hex("data"));
                return c =>
                {
                    var read = c.ReadWriteAsResult(group, offset, (int)length, data);
                    read.ThrowOnError();
                    return new { data = Hex(read.Data) };
                };
            }
            case "read-by-name":
            {
                var (symbol, length) = (flags.Need("symbol"), flags.Number("length", null, 1, 1 << 20));
                return c => new { data = Hex((byte[])c.ReadAny(symbol, typeof(byte[]), [(int)length])) };
            }
            case "symbol-info":
            {
                var symbol = flags.Need("symbol");
                return c => Entry(c.ReadSymbol(symbol));
            }
            case "symbol-version": return c => new { version = c.ReadAny<byte>((uint)AdsReservedIndexGroup.SymbolVersion, 0) };
            case "system-state":
                return c =>
                {
                    var read = c.ReadSysServState();
                    read.ThrowOnError();
                    var s = read.Value;
                    return new { adsState = (int)s.AdsState, deviceState = s.DeviceState, restartIndex = s.RestartIndex, version = new { major = s.Version, minor = s.Revision, build = s.Build } };
                };
            case "types":
                return c => new
                {
                    types = Loader(c).DataTypes.Select(t => new
                    {
                        name = t.Name, size = t.ByteSize,
                        members = t is IStructType s ? s.Members.Select(m => new { name = m.InstanceName, type = m.TypeName, size = m.ByteSize, offset = m.ByteOffset }).ToArray() : [],
                    }).ToArray(),
                };
            case "write-value":
            {
                var (name, value) = (flags.Need("symbol"), flags.Json("value"));
                return c =>
                {
                    var symbol = Symbol(c, name);
                    ((IValueSymbol)symbol).WriteValue(Net(symbol.DataType!, value));
                    return new { };
                };
            }
            case "subscribe": return Subscribe(flags, timeout);
            case "read-value":
            {
                var name = flags.Need("symbol");
                return c => new { value = Value(Symbol(c, name)) };
            }
            case "call":
            {
                var (symbol, method, arguments) = (flags.Need("symbol"), flags.Need("method"), flags.Object("arguments"));
                return c => Call(c, symbol, method, arguments);
            }
            case "symbols":
                return c => new
                {
                    symbols = Symbols(c).Select(Entry).ToArray(),
                };
            case "notify":
            {
                var (symbol, data) = (flags.Need("symbol"), flags.Hex("data"));
                return c =>
                {
                    var samples = new Samples<string>(c, e => Hex(e.Data));
                    var handle = c.AddDeviceNotification(symbol, data.Length, new NotificationSettings(AdsTransMode.OnChange, 50, 0), null);
                    if (!samples.Wait(handle, 1, timeout)) throw new TimeoutException("no first notification");
                    var variable = c.CreateVariableHandle(symbol);
                    c.Write(variable, data);
                    if (!samples.Wait(handle, 2, timeout)) throw new TimeoutException("no notification of the change");
                    c.DeleteDeviceNotification(handle);
                    return new { samples = samples.Of(handle) };
                };
            }
#if !MQTT // the older packages have other types for these, and the other adapter tests them
            case "sum-read" or "sum-read-ex" or "sum-read-ex2":
            {
                var items = Items(flags, i => i is [var g, var o, var l] ? new IgIoSumReadEntry(Number(g), Number(o), Length(l)) : null);
                return c =>
                {
                    // No fallback to single reads: the sum command is what is tested.
                    if (op == "sum-read")
                    {
                        var sum = new SumRead(c, items, SumCommandErrorStrategy.Relaxed, SumFallbackMode.Sum);
                        return new { items = Blocks(sum, sum.ReadRaw()) };
                    }
                    SumReadExBase ex = op == "sum-read-ex"
                        ? new SumReadEx(c, items, SumCommandErrorStrategy.Relaxed, SumFallbackMode.Sum)
                        : new SumReadEx2(c, items, SumCommandErrorStrategy.Relaxed, SumFallbackMode.Sum);
                    return new { items = Blocks(ex, ex.ReadRaw()) };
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
            case "sum-handles":
            {
                var symbols = flags.Need("symbols").Split(',');
                if (symbols.Contains("")) throw new UsageException("--symbols has an empty name");
                return c =>
                {
                    var create = new SumCreateHandles(c, symbols, SumCommandErrorStrategy.Relaxed, SumFallbackMode.Sum);
                    var (items, handles) = Handles(create, create.CreateHandles());
                    if (handles.Length == 0) return new { items, released = Array.Empty<object>() };
                    var release = new SumReleaseHandles(c, handles, SumCommandErrorStrategy.Relaxed, SumFallbackMode.Sum);
                    return new { items, released = Handles(release, release.ReleaseHandles()).Items };
                };
            }
            case "sum-notify":
            {
                var items = Items(flags, i => i is [var g, var o, var l] ? (Group: Number(g), Offset: Number(o), Length: Length(l)) : ((uint Group, uint Offset, int Length)?)null).Select(i => i!.Value).ToList();
                return c =>
                {
                    // The package has the group of the handles in its request, and takes no other one.
                    if (items.Any(i => i.Group != (uint)AdsReservedIndexGroup.SymbolValueByHandle)) throw new UnsupportedException("the package subscribes in a sum command to handles only, which are offsets in index group 61445");
                    var add = new SumAddNotifications(c, items.Select(i => i.Offset).ToArray(), items.Select(i => i.Length).ToArray(),
                        new NotificationSettings(AdsTransMode.OnChange, 50, 0), SumCommandErrorStrategy.Relaxed, SumFallbackMode.Sum);
                    var (added, handles) = Handles(add, add.CreateHandles());
                    if (handles.Length == 0) return new { items = added, removed = Array.Empty<object>() };
                    var delete = new SumDeleteNotifications(c, handles, SumCommandErrorStrategy.Relaxed, SumFallbackMode.Sum);
                    return new { items = added, removed = Handles(delete, delete.ReleaseHandles()).Items };
                };
            }
#endif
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

    /// <summary>The error of each item, and the handles of those without one.</summary>
    static (object[] Items, uint[] Handles) Handles(SumCommandBase sum, ResultSumHandles result)
    {
        result.ThrowOnError();
        if (!sum.ExecutedAsSum) throw new InvalidOperationException("not executed as a sum command");
        return (result.SubErrors!.Select(e => (object)new { adsError = (uint)e }).ToArray(),
            result.Handles!.Where((_, i) => result.SubErrors![i] == AdsErrorCode.NoError).ToArray());
    }

    static object Entry(ISymbol s) => new
    {
        name = s.InstancePath, type = s.TypeName, size = s.ByteSize,
        indexGroup = ((IProcessImageAddress)s).IndexGroup, indexOffset = ((IProcessImageAddress)s).IndexOffset,
    };

    static Func<AdsClient, object> Subscribe(Flags flags, int timeout)
    {
        var symbol = flags.Need("symbol");
        var mode = flags.Need("mode") switch
        {
            "on-change" => AdsTransMode.OnChange,
            "cyclic" => AdsTransMode.Cyclic,
            var m => throw new UsageException($"--mode {m} is not on-change or cyclic"),
        };
        // The package takes milliseconds.
        var settings = new NotificationSettings(mode, (int)flags.Number("cycle-ms", null, 0, 600000), (int)flags.Number("max-delay-ms", null, 0, 600000));
        var count = (int)flags.Number("count", null, 1, 10000);
        var writes = flags.Get("writes")?.Split(',').Select(w => Flags.ParseHex("writes", w)).ToArray() ?? [];
        return c =>
        {
            var samples = new Samples<object>(c, e => new { data = Hex(e.Data), timestamp = e.TimeStamp.UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'") });
            var handle = c.AddDeviceNotification(symbol, c.ReadSymbol(symbol).ByteSize, settings, null);
            void Wait(int wanted)
            {
                if (!samples.Wait(handle, wanted, timeout)) throw new TimeoutException($"notification {samples.Of(handle).Length + 1} did not arrive");
            }
            Wait(1);
            var variable = writes.Length > 0 ? c.CreateVariableHandle(symbol) : 0;
            foreach (var data in writes)
            {
                var before = samples.Of(handle).Length;
                c.Write(variable, data);
                Wait(before + 1);
            }
            Wait(count);
            if (writes.Length > 0) c.DeleteVariableHandle(variable);
            c.DeleteDeviceNotification(handle);
            return new { samples = samples.Of(handle).Take(count).ToArray() };
        };
    }

    // Samples has what each notification of a client got. The package has one of its own, for the version of the
    // symbols (index group 0xF008), and its samples come to the same event.
    sealed class Samples<T>
    {
        readonly List<(uint Handle, T Value)> got = [];

        public Samples(AdsClient c, Func<AdsNotificationEventArgs, T> value) => c.AdsNotification += (_, e) =>
        {
            var v = value(e);
            lock (got)
            {
                got.Add((e.Handle, v));
                Monitor.PulseAll(got);
            }
        };

        public T[] Of(uint handle)
        {
            lock (got) return got.Where(s => s.Handle == handle).Select(s => s.Value).ToArray();
        }

        public bool Wait(uint handle, int wanted, int each)
        {
            lock (got)
            {
                while (Of(handle).Length < wanted)
                    if (!Monitor.Wait(got, each)) return false;
                return true;
            }
        }
    }

    // PlcOpenTypes: with TimeSpan and DateTime a value could lose digits.
    static ISymbolLoader Loader(AdsClient client)
    {
        // The package asks the device how it encodes a STRING when somebody wants to know, and the first loader does not.
        _ = client.DefaultValueEncoding;
        return SymbolLoaderFactory.Create(client, new SymbolLoaderSettings(SymbolsLoadMode.Flat, ValueCreationModes.Primitives | ValueCreationModes.PlcOpenTypes, ValueAccessMode.SymbolicByHandle));
    }

    static ISymbolCollection<ISymbol> Symbols(AdsClient client) => Loader(client).Symbols;

    /// <summary>A symbol of the list, or a member or an element of one.</summary>
    static ISymbol Symbol(AdsClient client, string name)
    {
        var found = Find(Symbols(client), name) ?? Symbols(client)[name]; // which throws its own exception
        // With the settings of Loader, the value of a VARIANT has no type.
        return IsVariant(found.DataType) ? Find(SymbolLoaderFactory.Create(client, new SymbolLoaderSettings(SymbolsLoadMode.VirtualTree)).Symbols, name)! : found;
    }

    static ISymbol? Find(ISymbolCollection<ISymbol> symbols, string name) =>
        new SymbolIterator(symbols, true).FirstOrDefault(s => s.InstancePath.Equals(name, StringComparison.OrdinalIgnoreCase));

    /// <summary>The .NET value of the JSON one, for the package to encode: an array, an object of a class, or a number.</summary>
    static object Net(IDataType type, JsonElement v)
    {
        switch (type)
        {
            case IArrayType a:
                var array = Array.CreateInstance(NetType(a.ElementType!), a.Dimensions.Select(d => d.ElementCount).ToArray());
                Fill(array, a.ElementType!, v, []);
                return array;
            case IEnumType e: return Net(e.BaseType!, v);
            case IAliasType l: return Net(l.BaseType!, v);
        }
        // The package takes the type of a VARIANT from the .NET type of its value.
        if (IsVariant(type))
            return v.ValueKind == JsonValueKind.Null ? null! : Net(v.GetProperty("type").GetString()!, v.GetProperty("value"));
        var value = v.Deserialize(NetType(type), Fixture.Fields) ?? throw new InvalidDataException($"no value of {type.Name}");
        return type.Name switch
        {
            "TIME" => new TIME((uint)value),
            "TIME_OF_DAY" or "TOD" => new TOD((uint)value),
            "DATE" => new DATE((uint)value),
            "DATE_AND_TIME" or "DT" => new DT((uint)value),
            "LTIME" => new LTIME((ulong)value),
            _ => value,
        };
    }

    /// <param name="type">Null when the device does not describe the type.</param>
    static bool IsVariant(IDataType? type) => type?.Name is "VARIANT" or "VARIANTTYPE";

    /// <summary>A value of an elementary type, a string, or an array with one dimension of the first.</summary>
    static object Net(string type, JsonElement v)
    {
        if (Fixture.Primitives.TryGetValue(type, out var net)) return v.Deserialize(net)!;
        if (type.StartsWith("STRING(", StringComparison.Ordinal)) return v.GetString()!;
        return type.StartsWith("ARRAY [", StringComparison.Ordinal) && Fixture.Primitives.TryGetValue(type[(type.IndexOf("] OF ", StringComparison.Ordinal) + 5)..], out net)
            ? v.Deserialize(net.MakeArrayType())! : throw new UsageException($"no value of {type} for a VARIANT");
    }

    static void Fill(Array array, IDataType element, JsonElement v, int[] at)
    {
        if (at.Length == array.Rank) { array.SetValue(Net(element, v), at); return; }
        if (v.GetArrayLength() != array.GetLength(at.Length)) throw new InvalidDataException("wrong number of elements");
        foreach (var (e, i) in v.EnumerateArray().Select((e, i) => (e, i))) Fill(array, element, e, [.. at, i]);
    }

    static Type NetType(IDataType type) => type switch
    {
        IEnumType e => NetType(e.BaseType!),
        IAliasType l => NetType(l.BaseType!),
        IStringType => typeof(string),
        _ when type.Name == "BIT" => typeof(bool),
        IStructType when Fixture.Structures.TryGetValue(type.Name, out var structure) => structure,
        // The names of the package, when the device does not describe the type.
        _ when type.Name is "TOD" or "DT" => typeof(uint),
        _ when Fixture.Primitives.TryGetValue(type.Name, out var net) => net,
        _ => throw new InvalidDataException($"{type.Name} has no class for a value"),
    };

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
        Loader(client).DataTypes[name];

    static object Argument(string type, AdsClient client, JsonElement v)
    {
        // A device need not list elementary types and strings in its type table.
        if (v.ValueKind == JsonValueKind.String) return v.GetString()!;
        if (Fixture.Primitives.TryGetValue(type, out var net)) return v.Deserialize(net)!;
        switch (TypeOf(type, client))
        {
            case IArrayType a: return Net(a, v);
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
            case IUnionInstance u: return u.FieldInstances.ToDictionary(f => f.InstanceName, Value);
            case IStructInstance s when !IsVariant(s.DataType): return s.MemberInstances.ToDictionary(m => m.InstanceName, Value);
            case IArrayInstance a: return Nested(a.Elements.Select(Value).ToArray(), ((IArrayType)a.DataType!).Dimensions.Select(d => d.ElementCount).ToArray());
        }
        return ((IValueSymbol)symbol).ReadValue() switch
        {
            IEnumValue e => e.Value,
            TimeBase t => t.Ticks,
            LTimeBase t => t.Ticks,
            DateBase d => d.Ticks,
            var value => value,
        };
    }

    /// <summary>A list in a list for each dimension.</summary>
    static object?[] Nested(object?[] elements, int[] counts) =>
        counts.Length < 2 ? elements : elements.Chunk(elements.Length / counts[0]).Select(e => (object?)Nested(e, counts[1..])).ToArray();
}

/// <summary>The flags ask for what the package cannot express.</summary>
sealed class UnsupportedException(string message) : Exception(message);
