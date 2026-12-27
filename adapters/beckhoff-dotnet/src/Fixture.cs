// SPDX-License-Identifier: MIT
using System.Buffers.Binary;
using System.Runtime.InteropServices;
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
    readonly Dictionary<(string Type, string Method), JsonElement> _methods = [];
    /// <summary>The function blocks that a program is behind, and not recorded calls (docs/TRANSACTIONS.md).</summary>
    public Dictionary<string, JsonElement> Programs { get; } = [];

    public static readonly Dictionary<string, Type> Primitives = new()
    {
        ["BOOL"] = typeof(bool), ["BYTE"] = typeof(byte), ["SINT"] = typeof(sbyte), ["INT"] = typeof(short), ["UINT"] = typeof(ushort),
        ["DINT"] = typeof(int), ["UDINT"] = typeof(uint), ["LINT"] = typeof(long), ["REAL"] = typeof(float), ["LREAL"] = typeof(double),
        ["WORD"] = typeof(ushort), ["DWORD"] = typeof(uint), ["LWORD"] = typeof(ulong), ["USINT"] = typeof(byte), ["ULINT"] = typeof(ulong),
        // The package has no data type number for TimeSpan and DateTime.
        ["TIME"] = typeof(uint), ["TIME_OF_DAY"] = typeof(uint), ["DATE"] = typeof(uint), ["DATE_AND_TIME"] = typeof(uint),
        ["LTIME"] = typeof(ulong), ["LTIME_OF_DAY"] = typeof(ulong), ["LDATE"] = typeof(ulong), ["LDATE_AND_TIME"] = typeof(ulong),
    };

    [GeneratedRegex(@"^(W?)STRING\((\d+)\)$")] private static partial Regex StringName();
    [GeneratedRegex(@"^ARRAY \[(-?\d+\.\.-?\d+(?:,-?\d+\.\.-?\d+)*)\] OF (.+)$")] private static partial Regex ArrayName();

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

    /// <summary>A structure whose size counts the padding: the package takes the size before an offset is set.</summary>
    sealed class Structure(string name) : StructType(name)
    {
        public void Add(Member member, int align)
        {
            var offset = (ByteSize + align - 1) / align * align;
            this.AddAligned(member);
            ((IAlignmentSet)member).SetOffset(offset);
            Size = offset + member.ByteSize;
        }
    }

    void Define(JsonElement t)
    {
        var name = t.GetProperty("name").GetString()!;
        _definitions[name] = t;
        switch (t.GetProperty("kind").GetString())
        {
            case "struct":
                // Natural alignment, the default of TwinCAT 3. The package
                // packs members, so each offset is set explicitly.
                var s = new Structure(name);
                foreach (var m in t.GetProperty("members").EnumerateArray())
                {
                    var type = m.GetProperty("type").GetString()!;
                    s.Add(new Member(m.GetProperty("name").GetString()!, Resolve(type)), AlignOf(type));
                }
                if (s.ByteSize % AlignOf(name) != 0) throw new InvalidDataException($"{name} needs padding at its end, which a fixture must not");
                Types[name] = s;
                break;
            case "function-block":
                var methods = new RpcMethodCollection();
                foreach (var m in t.GetProperty("methods").EnumerateArray())
                {
                    var method = new RpcMethod(m.GetProperty("name").GetString()!);
                    foreach (var p in m.GetProperty("parameters").EnumerateArray())
                        method.AddParameter(p.GetProperty("name").GetString()!, Resolve(p.GetProperty("type").GetString()!), p.GetProperty("direction").GetString() switch
                        {
                            "in" => MethodParamFlags.In,
                            "out" => MethodParamFlags.Out,
                            _ => MethodParamFlags.In | MethodParamFlags.Out,
                        });
                    if (m.GetProperty("returns").GetString() is { } returns) method.SetReturnType(Resolve(returns));
                    methods.Add(method);
                    _methods[(name, method.Name)] = m;
                }
                var members = new MemberCollection();
                foreach (var m in t.GetProperty("members").EnumerateArray())
                    members.Add(new Member(m.GetProperty("name").GetString()!, Resolve(m.GetProperty("type").GetString()!)));
                if (members.Count != 1) throw new InvalidDataException($"{name}: this adapter declares one member only");
                Types[name] = new StructType(name, null, members, methods);
                if (t.TryGetProperty("program", out var program)) Programs[name] = program;
                break;
            case "enum":
                var numbers = t.GetProperty("values");
                var under = t.GetProperty("base").GetString()!;
                Types[name] = under switch
                {
                    "INT" => Enumeration<short>(name, under, numbers),
                    "DINT" => Enumeration<int>(name, under, numbers),
                    _ => throw new InvalidDataException($"{name}: this adapter has no enumeration on {under}"),
                };
                break;
            case "alias": Types[name] = new AliasType(name, Resolve(t.GetProperty("base").GetString()!)); break;
            default: throw new InvalidDataException($"unknown kind of type {name}");
        }
    }

    EnumType<T> Enumeration<T>(string name, string type, JsonElement numbers) where T : struct, IConvertible
    {
        var values = new EnumValueCollection<T>();
        foreach (var v in numbers.EnumerateObject()) values.AddValue(v.Name, v.Value.Deserialize<T>()!);
        return new EnumType<T>(name, Resolve(type), values);
    }

    int AlignOf(string type)
    {
        if (_definitions.TryGetValue(type, out var d))
            return d.TryGetProperty("base", out var under) ? AlignOf(under.GetString()!)
                : d.GetProperty("members").EnumerateArray().Max(m => AlignOf(m.GetProperty("type").GetString()!));
        if (ArrayName().Match(type) is { Success: true } a) return AlignOf(a.Groups[2].Value);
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
            var dimensions = new DimensionCollection();
            foreach (var d in a.Groups[1].Value.Split(',').Select(d => d.Split(".."))) dimensions.AddDimension(new Dimension(int.Parse(d[0]), int.Parse(d[1]) - int.Parse(d[0]) + 1));
            type = new ArrayType(Resolve(a.Groups[2].Value), dimensions);
        }
        else throw new InvalidDataException($"unknown type {name}");
        return Types[name] = type;
    }

    /// <summary>
    /// The recorded answer to a call: sets the outputs and gives the return
    /// value, or false when the fixture has no call with these arguments.
    /// The package decodes the input and encodes the result.
    /// </summary>
    public bool Call(string type, string method, object?[] parameters, out object? returnValue)
    {
        returnValue = null;
        var m = _methods[(type, method)];
        var declared = m.GetProperty("parameters").EnumerateArray()
            .Select((p, i) => (Index: i, Name: p.GetProperty("name").GetString()!, Type: p.GetProperty("type").GetString()!, In: p.GetProperty("direction").GetString() != "out", Out: p.GetProperty("direction").GetString() != "in")).ToList();
        foreach (var call in m.GetProperty("calls").EnumerateArray())
        {
            if (!declared.Where(p => p.In).All(p => Bytes(p.Type, call.GetProperty("arguments").GetProperty(p.Name)).AsSpan().SequenceEqual(Received(p.Type, parameters[p.Index])))) continue;
            foreach (var p in declared.Where(p => p.Out)) parameters[p.Index] = Answer(p.Type, call.GetProperty("outputs").GetProperty(p.Name));
            if (m.GetProperty("returns").GetString() is { } returns) returnValue = Answer(returns, call.GetProperty("returnValue"));
            return true;
        }
        return false;
    }

    byte[] Bytes(string type, JsonElement v)
    {
        var data = new byte[Resolve(type).ByteSize];
        Encode(type, v, data);
        return data;
    }

    byte[] Received(string type, object? value) =>
        value as byte[] ?? Bytes(type, JsonSerializer.SerializeToElement(value ?? throw new InvalidDataException($"no value of {type}")));

    object Answer(string type, JsonElement v) =>
        Primitives.TryGetValue(type, out var net) ? v.Deserialize(net)! : StringName().IsMatch(type) ? v.GetString()!
        : ArrayName().Match(type) is { Success: true } a && Primitives.TryGetValue(a.Groups[2].Value, out var element) ? v.Deserialize(element.MakeArrayType())!
        : Structures.TryGetValue(type, out var structure) ? v.Deserialize(structure, Fields)! : throw new InvalidDataException($"{type} has no class for a result");

    // The package decodes a structure in an input to bytes, but encodes one in a
    // result only from a class with its layout.
    public static readonly Dictionary<string, Type> Structures = new() { ["ST_Sample"] = typeof(Sample), ["ST_Inner"] = typeof(Inner), ["ST_Outer"] = typeof(Outer) };
    public static readonly JsonSerializerOptions Fields = new() { IncludeFields = true };

    [StructLayout(LayoutKind.Sequential, Pack = 8)]
    sealed class Sample
    {
        [MarshalAs(UnmanagedType.I1)] public bool flag;
        public int count;
        public double ratio;
    }

    // To write a value, the client goes by the names, and not by the layout.
    sealed record Inner(byte small, long large);
    sealed record Outer(bool flag, Inner inner, short[] list);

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
            // The value of an array with more dimensions is a list of lists.
            var element = a.Groups[1].Value.Split(',', 2) is [_, var rest] ? $"ARRAY [{rest}] OF {a.Groups[2].Value}" : a.Groups[2].Value;
            int size = Resolve(element).ByteSize, i = 0;
            if (v.GetArrayLength() * size != to.Length) throw new InvalidDataException($"{type}: wrong number of elements");
            foreach (var e in v.EnumerateArray()) Encode(element, e, to.Slice(size * i++, size));
        }
        else if (StringName().Match(type) is { Success: true } s)
        {
            var raw = (s.Groups[1].Length > 0 ? Encoding.Unicode : Encoding.Latin1).GetBytes(v.GetString()!);
            if (raw.Length >= to.Length) throw new InvalidDataException($"{type}: the text is too long");
            raw.CopyTo(to);
        }
        else EncodePrimitive(type, v, to);
    }

    public static void EncodePrimitive(string type, JsonElement v, Span<byte> to)
    {
        switch (type)
        {
            case "BOOL": to[0] = v.GetBoolean() ? (byte)1 : (byte)0; break;
            case "BYTE" or "USINT": to[0] = v.GetByte(); break;
            case "SINT": to[0] = (byte)v.GetSByte(); break;
            case "INT": BinaryPrimitives.WriteInt16LittleEndian(to, v.GetInt16()); break;
            case "UINT" or "WORD": BinaryPrimitives.WriteUInt16LittleEndian(to, v.GetUInt16()); break;
            case "DINT": BinaryPrimitives.WriteInt32LittleEndian(to, v.GetInt32()); break;
            case "UDINT" or "DWORD" or "TIME" or "TIME_OF_DAY" or "DATE" or "DATE_AND_TIME": BinaryPrimitives.WriteUInt32LittleEndian(to, v.GetUInt32()); break;
            case "LINT": BinaryPrimitives.WriteInt64LittleEndian(to, v.GetInt64()); break;
            case "ULINT" or "LWORD" or "LTIME" or "LTIME_OF_DAY" or "LDATE" or "LDATE_AND_TIME": BinaryPrimitives.WriteUInt64LittleEndian(to, v.GetUInt64()); break;
            case "REAL": BinaryPrimitives.WriteSingleLittleEndian(to, v.GetSingle()); break;
            case "LREAL": BinaryPrimitives.WriteDoubleLittleEndian(to, v.GetDouble()); break;
            default:
                if (StringName().Match(type) is not { Success: true } s || s.Groups[1].Length > 0) throw new InvalidDataException($"unknown type {type}");
                var raw = Encoding.Latin1.GetBytes(v.GetString()!);
                if (raw.Length >= to.Length) throw new InvalidDataException($"{type}: the text is too long");
                raw.CopyTo(to);
                break;
        }
    }

    public static object DecodePrimitive(string type, ReadOnlySpan<byte> from) => type switch
    {
        "BOOL" => from[0] != 0,
        "BYTE" => from[0],
        "UDINT" => BinaryPrimitives.ReadUInt32LittleEndian(from),
        "DINT" => BinaryPrimitives.ReadInt32LittleEndian(from),
        "LREAL" => BinaryPrimitives.ReadDoubleLittleEndian(from),
        _ => throw new InvalidDataException($"no {type} in the structure of a call"),
    };
}
