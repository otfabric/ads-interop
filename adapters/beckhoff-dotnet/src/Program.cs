// SPDX-License-Identifier: MIT
// ads-interop adapter for Beckhoff's TwinCAT.Ads packages: the commands of
// docs/CONTAINER_CONTRACT.md. With MQTT defined, it is the adapter
// beckhoff-dotnet-mqtt: the last packages that have ADS over MQTT, and only that.
using System.Net;
using System.Reflection;
using System.Text.Encodings.Web;
using System.Text.Json;
using Microsoft.Extensions.Configuration;
using TwinCAT.Ads;
using TwinCAT.Ams;

namespace AdsInterop;

/// <summary>An invocation the contract refuses before anything is sent (exit 2).</summary>
sealed class UsageException(string message) : Exception(message);

static class Program
{
#if MQTT
    public const string Adapter = "beckhoff-dotnet-mqtt";
    public static readonly string[] BrokerFlags = ["mqtt", "mqtt-network"];
#else
    public const string Adapter = "beckhoff-dotnet";
    public static readonly string[] BrokerFlags = [];
#endif
    static readonly JsonSerializerOptions Json = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

#if MQTT
    public static readonly string[] Operations =
        ["device-info", "state", "read", "write", "read-raw", "write-raw", "read-value", "symbols", "notify",
         "write-control", "read-write", "write-value", "read-by-name", "symbol-info", "types", "symbol-version", "subscribe"];
    static readonly string[] ServerOperations = Operations;
    static readonly string[] Fixtures = ["baseline", "types"];
#else
    public static readonly string[] Operations =
        ["device-info", "state", "read", "write", "read-raw", "write-raw", "read-value", "symbols", "notify", "sum-read", "sum-write", "sum-read-write", "call",
         "write-control", "read-write", "write-value", "read-by-name", "symbol-info", "types", "symbol-version", "subscribe", "sum-read-ex", "sum-read-ex2", "sum-handles", "sum-notify", "system-state"];

    // The package's server refuses every sum command as an unknown service.
    static readonly string[] ServerOperations =
        ["device-info", "state", "read", "write", "read-raw", "write-raw", "read-value", "symbols", "notify", "call",
         "write-control", "read-write", "write-value", "read-by-name", "symbol-info", "types", "symbol-version", "subscribe",
         "file-read", "file-write", "file-delete", "file-list", "file-append", "file-rename", "system-state"];

    static readonly string[] Fixtures = ["baseline", "files", "methods", "transactions", "transactions-other-layout", "types"];
#endif

    // Set in Main, before anything of the package can write to the console.
    static TextWriter Out = TextWriter.Null;

    public static void Print(object document) { Out.WriteLine(JsonSerializer.Serialize(document, Json)); Out.Flush(); }

    static async Task<int> Main(string[] args)
    {
        Out = Console.Out;
        Console.SetOut(Console.Error); // stdout carries documents only
        try
        {
            switch (args.Length == 0 ? "server" : args[0])
            {
                case "server": return await ServerCommand.Run(new Flags(args.Skip(1), ["fixture", "port", "route", "tls-cert", "tls-ca", "local-router", "local-socket", "ads-port", .. BrokerFlags]));
                case "client": return await ClientCommand.Run(args.Skip(1).ToArray());
                case "print-capabilities": Capabilities(); return 0;
                case "print-fixture":
                    var path = Fixture.PathOf(args.Length > 1 ? args[1] : "baseline");
                    if (!File.Exists(path)) { Console.Error.WriteLine("no such fixture"); return 1; }
                    Out.Write(File.ReadAllText(path)); Out.Flush(); return 0;
                case "version": Out.WriteLine($"{Adapter} {AdapterVersion} (Beckhoff.TwinCAT.Ads {UpstreamVersion})"); Out.Flush(); return 0;
                default: throw new UsageException($"unknown command {args[0]}");
            }
        }
        catch (UsageException e) { Console.Error.WriteLine($"usage: {e.Message}"); return 2; }
    }

    public static string AdapterVersion => Environment.GetEnvironmentVariable("ADAPTER_VERSION") ?? "dev";

    static string UpstreamVersion =>
        typeof(AdsClient).Assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()!.InformationalVersion.Split('+')[0];

    static void Capabilities() => Print(new
    {
        schemaVersion = "1.0",
        adapter = Adapter,
        adapterVersion = AdapterVersion,
        protocol = "ads",
        upstream = new { name = "Beckhoff.TwinCAT.Ads", version = UpstreamVersion, license = "MIT", independentEngine = true },
        roles = new { server = true, client = true },
        clientOperations = Operations,
        serverOperations = ServerOperations,
        fixtures = Fixtures,
#if MQTT
        mqtt = new[] { "client", "server" },
#else
        secureAds = new { client = new[] { "shared-ca", "fingerprint" }, server = new[] { "shared-ca" }, login = new[] { "client" } },
        localRouter = new { client = new[] { "tcp", "unix" }, server = new[] { "tcp", "unix" }, router = new[] { "tcp", "unix" } },
#endif
    });

    /// <summary>The configuration of the in-process AMS router, which both roles need.</summary>
    public static IConfiguration RouterConfiguration(string netId, int port, IEnumerable<(string NetId, IPAddress Address)> routes, Tls? tls = null, LocalRouter? channel = null)
    {
        var values = new Dictionary<string, string?>
        {
            ["AmsRouter:Name"] = "ads-interop",
            ["AmsRouter:NetId"] = netId,
            ["AmsRouter:ChannelProtocol"] = "Ads",
            ["AmsRouter:TcpPort"] = port.ToString(),
            ["AmsRouter:LoopbackIP"] = "127.0.0.1",
            ["AmsRouter:LoopbackPort"] = "48900",
        };
        channel?.Configure(values);
        foreach (var (route, i) in routes.Select((r, i) => (r, i)))
        {
            values[$"AmsRouter:RemoteConnections:{i}:Name"] = $"route{i}";
            values[$"AmsRouter:RemoteConnections:{i}:Address"] = route.Address.ToString();
            values[$"AmsRouter:RemoteConnections:{i}:NetId"] = route.NetId;
        }
        if (tls != null)
        {
            // Nothing without TLS, except on loopback.
            values["AmsRouter:AllowUnsecureAds"] = "false";
            values["AmsRouter:SecureTcpPort"] = port.ToString();
            values["AmsRouter:TcpPort"] = "48898";
            var at = tls.Incoming ? "AmsRouter:Server:Tls" : "AmsRouter:RemoteConnections:0:Tls";
            values[$"{at}:Cert"] = tls.Cert;
            values[$"{at}:Key"] = tls.Cert;
            if (tls.Ca != null) values[$"{at}:CA:0"] = tls.Ca;
            if (tls.Fingerprint != null) { values[$"{at}:SelfSigned"] = "true"; values[$"{at}:Fingerprint"] = tls.Fingerprint; }
            if (tls.User != null) { values[$"{at}:User"] = tls.User; values[$"{at}:Password"] = tls.Password; }
        }
        return new ConfigurationBuilder().AddInMemoryCollection(values).Build();
    }
}

/// <summary>Settings of Secure ADS. The file of the certificate has its key as well.</summary>
sealed record Tls(string Cert, string? Ca, string? Fingerprint, bool Incoming, string? User, string? Password)
{
    /// <summary>Null when no flag asks for TLS.</summary>
    public static Tls? Of(Flags flags, bool incoming)
    {
        var (cert, ca, pin) = (flags.Get("tls-cert"), flags.Get("tls-ca"), flags.Get("tls-fingerprint"));
        var (user, password) = (flags.Get("tls-user"), flags.Get("tls-password"));
        if (cert == null) return (ca ?? pin ?? user ?? password) == null ? null : throw new UsageException("--tls-cert is required for TLS");
        if ((ca == null) == (pin == null)) throw new UsageException("--tls-cert needs --tls-ca, or --tls-fingerprint in a client");
        foreach (var file in new[] { cert, ca }) if (file != null && !File.Exists(file)) throw new UsageException($"{file} does not exist");
        if ((user == null) != (password == null) || user != null && pin == null) throw new UsageException("--tls-user and --tls-password go together, and with --tls-fingerprint");
        return new Tls(cert, ca, pin, incoming, user, password);
    }
}

/// <summary>A broker for ADS over MQTT, and the name of the network there. Without TLS.</summary>
sealed record Broker(string Host, int Port, string Network)
{
    /// <summary>Null without --mqtt. Refuses the flags that do not go with it.</summary>
    public static Broker? Of(Flags flags, params string[] others)
    {
        var (at, network) = (flags.Get("mqtt"), flags.Get("mqtt-network"));
        if ((at == null) != (network == null)) throw new UsageException("--mqtt and --mqtt-network go together");
#if MQTT
        if (at == null) throw new UsageException("--mqtt is required: this adapter has ADS over MQTT only");
#else
        if (at == null) return null;
#endif
        foreach (var name in others) if (flags.All(name).Any()) throw new UsageException($"--mqtt does not go with --{name}");
        if (network!.Length == 0 || network.IndexOfAny(['+', '#']) >= 0) throw new UsageException("--mqtt-network has no + and #");
        return at.LastIndexOf(':') is > 0 and var i && int.TryParse(at[(i + 1)..], out var port) && port is > 0 and < 65536
            ? new Broker(at[..i], port, network) : throw new UsageException($"--mqtt {at} is not HOST:PORT");
    }

    public IConfiguration Configuration(string netId)
    {
#if MQTT
        // The package finds its MQTT part by name, so something has to use it.
        _ = new TwinCAT.Ads.Mqtt.MqttAmsServerNetFactory();
#endif
        return new ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string, string?>
        {
            ["ChannelProtocol"] = "AdsOverMqtt",
            ["AmsRouter:ChannelProtocol"] = "AdsOverMqtt",
            ["AmsRouter:Name"] = "ads-interop",
            ["AmsRouter:NetId"] = netId,
            ["AmsRouter:Mqtt:0:Address"] = Host,
            ["AmsRouter:Mqtt:0:Port"] = Port.ToString(),
            ["AmsRouter:Mqtt:0:Topic"] = Network,
        }).Build();
    }

    /// <summary>Why the broker cannot be reached, or null when it can.</summary>
    public string? Unreachable(int timeout)
    {
        try
        {
            using var probe = new System.Net.Sockets.TcpClient();
            return probe.ConnectAsync(Host, Port).Wait(timeout) ? null : "connect timed out";
        }
        catch (AggregateException e) { return e.InnerException!.Message; }
    }
}

/// <summary>Where a router takes the programs of its machine: a TCP endpoint or a socket.</summary>
sealed record LocalRouter(IPEndPoint? Tcp, string? Socket)
{
    public static LocalRouter Parse(string s)
    {
        if (s.StartsWith("unix:/", StringComparison.Ordinal)) return new LocalRouter(null, s[5..]);
        return IPEndPoint.TryParse(s, out var tcp) && tcp.Port != 0 ? new LocalRouter(tcp, null) : throw new UsageException($"{s} is neither IP:PORT nor unix:PATH");
    }

    public void Configure(Dictionary<string, string?> values)
    {
        if (Tcp != null)
        {
            values["AmsRouter:ChannelPortType"] = "Loopback";
            values["AmsRouter:LoopbackIP"] = Tcp.Address.ToString();
            values["AmsRouter:LoopbackPort"] = Tcp.Port.ToString();
            return;
        }
        AmsConfiguration.UnixDomainSocketPath = Socket;
        values["AmsRouter:ChannelPortType"] = "UnixSocket";
    }

    /// <summary>The settings of a program at such a router. It has no NetID of its own.</summary>
    public IConfiguration Program()
    {
        var values = new Dictionary<string, string?> { ["AmsRouter:ChannelProtocol"] = "Ads" };
        Configure(values);
        return new ConfigurationBuilder().AddInMemoryCollection(values).Build();
    }
}

/// <summary>"--name value" flags; a name may repeat.</summary>
sealed class Flags
{
    readonly List<(string Name, string Value)> _values = [];

    public Flags(IEnumerable<string> args, params string[] known)
    {
        var a = args.ToArray();
        for (int i = 0; i < a.Length; i += 2)
        {
            if (!a[i].StartsWith("--") || !known.Contains(a[i][2..])) throw new UsageException($"unknown flag {a[i]}");
            if (i + 1 == a.Length) throw new UsageException($"{a[i]} needs a value");
            _values.Add((a[i][2..], a[i + 1]));
        }
    }

    public IEnumerable<string> All(string name) => _values.Where(v => v.Name == name).Select(v => v.Value);
    public string? Get(string name) => All(name).LastOrDefault();
    public string Need(string name) => Get(name) ?? throw new UsageException($"--{name} is required");

    public uint Number(string name, uint? fallback = null, uint min = 0, uint max = uint.MaxValue)
    {
        var s = Get(name);
        if (s == null) return fallback ?? throw new UsageException($"--{name} is required");
        return ParseNumber(s) is { } n && n >= min && n <= max ? n : throw new UsageException($"--{name}: {s} is not {min} to {max}");
    }

    public static uint? ParseNumber(string s) => uint.TryParse(s, System.Globalization.NumberStyles.None, null, out var n) ? n : null;

    public byte[] Hex(string name) => ParseHex(name, Need(name));

    public static byte[] ParseHex(string name, string s)
    {
        try { return s.Length > 0 ? Convert.FromHexString(s) : throw new FormatException(); }
        catch (FormatException) { throw new UsageException($"--{name} is not hex"); }
    }

    public JsonElement Json(string name)
    {
        try { return JsonDocument.Parse(Need(name)).RootElement; }
        catch (JsonException) { throw new UsageException($"--{name} is not JSON"); }
    }

    public JsonElement Object(string name) =>
        Json(name) is { ValueKind: JsonValueKind.Object } o ? o : throw new UsageException($"--{name} is not a JSON object");

    public string NetId(string name) => CheckNetId(Need(name));

    public static string CheckNetId(string s) =>
        s.Split('.') is { Length: 6 } p && p.All(x => byte.TryParse(x, System.Globalization.NumberStyles.None, null, out _))
            ? s : throw new UsageException($"{s} is not an AMS NetID");
}
