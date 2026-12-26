// SPDX-License-Identifier: MIT
// ads-interop adapter for Beckhoff's TwinCAT.Ads packages: the commands of
// docs/CONTAINER_CONTRACT.md.
using System.Net;
using System.Reflection;
using System.Text.Encodings.Web;
using System.Text.Json;
using Microsoft.Extensions.Configuration;
using TwinCAT.Ads;

namespace AdsInterop;

/// <summary>An invocation the contract refuses before anything is sent (exit 2).</summary>
sealed class UsageException(string message) : Exception(message);

static class Program
{
    public const string Adapter = "beckhoff-dotnet";
    static readonly JsonSerializerOptions Json = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    public static readonly string[] Operations =
        ["device-info", "state", "read", "write", "read-raw", "write-raw", "read-value", "symbols", "notify", "sum-read", "sum-write", "sum-read-write", "call",
         "write-control", "read-write", "write-value", "read-by-name", "symbol-info", "types", "symbol-version", "subscribe", "sum-read-ex", "sum-read-ex2", "sum-handles", "sum-notify", "system-state"];

    // The package's server refuses every sum command as an unknown service.
    static readonly string[] ServerOperations =
        ["device-info", "state", "read", "write", "read-raw", "write-raw", "read-value", "symbols", "notify", "call",
         "write-control", "read-write", "write-value", "read-by-name", "symbol-info", "types", "symbol-version", "subscribe",
         "file-read", "file-write", "file-delete", "file-list", "file-append", "file-rename", "system-state"];

    static readonly string[] Fixtures = ["baseline", "files", "methods", "transactions", "transactions-other-layout", "types"];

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
                case "server": return await ServerCommand.Run(new Flags(args.Skip(1), "fixture", "port", "route"));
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
    });

    /// <summary>The configuration of the in-process AMS router, which both roles need.</summary>
    public static IConfiguration RouterConfiguration(string netId, int port, IEnumerable<(string NetId, IPAddress Address)> routes)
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
        foreach (var (route, i) in routes.Select((r, i) => (r, i)))
        {
            values[$"AmsRouter:RemoteConnections:{i}:Name"] = $"route{i}";
            values[$"AmsRouter:RemoteConnections:{i}:Address"] = route.Address.ToString();
            values[$"AmsRouter:RemoteConnections:{i}:NetId"] = route.NetId;
        }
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
