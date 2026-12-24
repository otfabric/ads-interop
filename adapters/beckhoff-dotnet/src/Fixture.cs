// SPDX-License-Identifier: MIT
using System.Buffers.Binary;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using TwinCAT.Ads;
using TwinCAT.Ads.TypeSystem;
using TwinCAT.TypeSystem;

namespace AdsInterop;

/// <summary>A fixture: its types as the package's type system, its values as bytes.</summary>
sealed partial class Fixture
{
    public required string Name { get; init; }
    public required string NetId { get; init; }
    public required ushort AdsPort { get; init; }
    public required string DeviceName { get; init; }
    public required AdsVersion DeviceVersion { get; init; }
    public required ushort AdsState { get; init; }
    public required ushort DeviceState { get; init; }
    public Dictionary<string, DataType> Types { get; } = [];
    readonly Dictionary<string, JsonElement> _definitions = [];
    public List<(string Name, DataType Type, byte[] Data)> Symbols { get; } = [];

    static readonly Dictionary<string, Type> Primitives = new()
    {
        ["BOOL"] = typeof(bool), ["BYTE"] = typeof(byte), ["SINT"] = typeof(sbyte), ["INT"] = typeof(short), ["UINT"] = typeof(ushort),
        ["DINT"] = typeof(int), ["UDINT"] = typeof(uint), ["LINT"] = typeof(long), ["REAL"] = typeof(float), ["LREAL"] = typeof(double),
    };

    [GeneratedRegex(@"^(W?)STRING\((\d+)\)$")] private static partial Regex StringName();
    [GeneratedRegex(@"^ARRAY \[(-?\d+)\.\.(-?\d+)\] OF (.+)$")] private static partial Regex ArrayName();

    public static string PathOf(string name) => name.Contains('/') ? name : $"/fixtures/{name}/fixture.json";

    public static Fixture Load(string path)
    {
        var root = JsonDocument.Parse(File.ReadAllText(path)).RootElement;
        var version = root.GetProperty("deviceVersion");
        var f = new Fixture
        {
            Name = root.GetProperty("name").GetString()!,
            NetId = Flags.CheckNetId(root.GetProperty("netId").GetString()!),
            AdsPort = root.GetProperty("adsPort").GetUInt16(),
            DeviceName = root.GetProperty("deviceName").GetString()!,
            DeviceVersion = new AdsVersion(version.GetProperty("major").GetInt32(), version.GetProperty("minor").GetInt32(), version.GetProperty("build").GetInt32()),
            AdsState = root.GetProperty("adsState").GetUInt16(),
            DeviceState = root.GetProperty("deviceState").GetUInt16(),
        };
        if (f.Name != new FileInfo(path).Directory!.Name) throw new InvalidDataException("the name is not the directory name");
        foreach (var t in root.GetProperty("types").EnumerateArray()) f.Define(t);
        foreach (var s in root.GetProperty("symbols").EnumerateArray())
        {
            var type = f.Resolve(s.GetProperty("type").GetString()!);
            var data = new byte[type.ByteSize];
            f.Encode(s.GetProperty("type").GetString()!, s.GetProperty("value"), data);
            f.Symbols.Add((s.GetProperty("name").GetString()!, type, data));
        }
        return f;
    }

    void Define(JsonElement t)
    {
        var name = t.GetProperty("name").GetString()!;
        _definitions[name] = t;
        switch (t.GetProperty("kind").GetString())
        {
            case "struct":
                var s = new StructType(name, null);
                // Natural alignment, the default of TwinCAT 3. The package
                // packs members, so each offset is set explicitly.
                foreach (var m in t.GetProperty("members").EnumerateArray())
                {
                    var type = m.GetProperty("type").GetString()!;
                    var member = new Member(m.GetProperty("name").GetString()!, Resolve(type));
                    var (end, align) = (s.ByteSize, AlignOf(type));
                    s.AddAligned(member);
                    ((IAlignmentSet)member).SetOffset((end + align - 1) / align * align);
                }
                if (s.ByteSize % AlignOf(name) != 0) throw new InvalidDataException($"{name} needs padding at its end, which this adapter cannot declare");
                Types[name] = s;
                break;
            case "enum":
                var values = new EnumValueCollection<int>();
                foreach (var v in t.GetProperty("values").EnumerateObject()) values.AddValue(v.Name, v.Value.GetInt32());
                Types[name] = new EnumType<int>(name, Resolve(t.GetProperty("base").GetString()!), values);
                break;
            case "alias": Types[name] = new AliasType(name, Resolve(t.GetProperty("base").GetString()!)); break;
            default: throw new InvalidDataException($"unknown kind of type {name}");
        }
    }

    int AlignOf(string type)
    {
        if (_definitions.TryGetValue(type, out var d))
            return d.TryGetProperty("base", out var under) ? AlignOf(under.GetString()!)
                : d.GetProperty("members").EnumerateArray().Max(m => AlignOf(m.GetProperty("type").GetString()!));
        if (ArrayName().Match(type) is { Success: true } a) return AlignOf(a.Groups[3].Value);
        if (StringName().Match(type) is { Success: true } s) return s.Groups[1].Length > 0 ? 2 : 1;
        return Resolve(type).ByteSize;
    }

    DataType Resolve(string name)
    {
        if (Types.TryGetValue(name, out var known)) return known;
        DataType type;
        if (Primitives.TryGetValue(name, out var net)) type = new PrimitiveType(name, net);
        else if (StringName().Match(name) is { Success: true } s)
            type = s.Groups[1].Length > 0 ? new WStringType(int.Parse(s.Groups[2].Value)) : new StringType(int.Parse(s.Groups[2].Value), Encoding.Latin1);
        else if (ArrayName().Match(name) is { Success: true } a)
        {
            int low = int.Parse(a.Groups[1].Value), high = int.Parse(a.Groups[2].Value);
            type = new ArrayType(Resolve(a.Groups[3].Value), new DimensionCollection().AddDimension(new Dimension(low, high - low + 1)));
        }
        else throw new InvalidDataException($"unknown type {name}");
        return Types[name] = type;
    }

    /// <summary>
    /// The bytes of a value. It goes by the names in the fixture: the package
    /// binds its types to each other only when the server registers them.
    /// </summary>
    void Encode(string type, JsonElement v, Span<byte> to)
    {
        if (_definitions.TryGetValue(type, out var definition))
        {
            if (definition.TryGetProperty("base", out var under)) { Encode(under.GetString()!, v, to); return; }
            var layout = ((StructType)Types[type]).Members;
            foreach (var (m, i) in definition.GetProperty("members").EnumerateArray().Select((m, i) => (m, i)))
                Encode(m.GetProperty("type").GetString()!, v.GetProperty(m.GetProperty("name").GetString()!), to.Slice(layout[i].Offset, layout[i].ByteSize));
        }
        else if (ArrayName().Match(type) is { Success: true } a)
        {
            int size = Resolve(a.Groups[3].Value).ByteSize, i = 0;
            if (v.GetArrayLength() * size != to.Length) throw new InvalidDataException($"{type}: wrong number of elements");
            foreach (var e in v.EnumerateArray()) Encode(a.Groups[3].Value, e, to.Slice(size * i++, size));
        }
        else if (StringName().Match(type) is { Success: true } s)
        {
            var raw = (s.Groups[1].Length > 0 ? Encoding.Unicode : Encoding.Latin1).GetBytes(v.GetString()!);
            if (raw.Length >= to.Length) throw new InvalidDataException($"{type}: the text is too long");
            raw.CopyTo(to);
        }
        else
        {
            switch (type)
            {
                case "BOOL": to[0] = v.GetBoolean() ? (byte)1 : (byte)0; break;
                case "BYTE": to[0] = v.GetByte(); break;
                case "SINT": to[0] = (byte)v.GetSByte(); break;
                case "INT": BinaryPrimitives.WriteInt16LittleEndian(to, v.GetInt16()); break;
                case "UINT": BinaryPrimitives.WriteUInt16LittleEndian(to, v.GetUInt16()); break;
                case "DINT": BinaryPrimitives.WriteInt32LittleEndian(to, v.GetInt32()); break;
                case "UDINT": BinaryPrimitives.WriteUInt32LittleEndian(to, v.GetUInt32()); break;
                case "LINT": BinaryPrimitives.WriteInt64LittleEndian(to, v.GetInt64()); break;
                case "REAL": BinaryPrimitives.WriteSingleLittleEndian(to, v.GetSingle()); break;
                case "LREAL": BinaryPrimitives.WriteDoubleLittleEndian(to, v.GetDouble()); break;
                default: throw new InvalidDataException($"unknown type {type}");
            }
        }
    }
}
