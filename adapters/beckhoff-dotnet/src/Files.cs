// SPDX-License-Identifier: MIT
using System.Buffers.Binary;
using System.Text;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Logging.Abstractions;
using TwinCAT.Ads;
using TwinCAT.Ads.Server;
using TwinCAT.Ads.SystemService;
using TwinCAT.Ads.TcpRouter;

namespace AdsInterop;

/// <summary>
/// The package's system service, on port 10000, with files in memory and the
/// state of index group 240. The package does the protocol and the target
/// description. It has no files: the numbers and what they do are from
/// Beckhoff's documentation of the PLC functions FB_FileOpen and so on, and the
/// layout of the data from AdsLib. docs/FILES.md says what is assumed.
/// </summary>
sealed class SystemService(AmsTcpIpRouter router, IConfiguration configuration, Fixture fixture)
    : SystemServiceServer(router, configuration, NullLoggerFactory.Instance)
{
    const uint Open = 120, Close = 121, Read = 122, Write = 123, Delete = 131, Rename = 132, Find = 133, State = 240;
    const int MostBytes = 64 << 20, MostOpen = 64, EntryLength = 324;

    [Flags]
    enum Mode : uint { Read = 1, Write = 2, Append = 4, Plus = 8, Binary = 16, Text = 32, EnsureDirectory = 64, EnableDirectory = 128, Overwrite = 256 }

    sealed class Stored { public byte[] Data = []; public DateTime Changed = DateTime.UtcNow; }
    sealed class Opened(Stored file, bool reads, bool writes, bool atEnd) { public Stored File = file; public bool Reads = reads, Writes = writes, AtEnd = atEnd; public int At; }

    // Names have the case of the one who made them, and are found without it, as in Windows.
    readonly SortedDictionary<string, Stored> _files = new(StringComparer.OrdinalIgnoreCase) { [@"\etc\passwd"] = new() { Data = new byte[888] } };
    readonly SortedSet<string> _directories = new(StringComparer.OrdinalIgnoreCase) { "", @"\etc", @"\data", @"\data\sub", @"\boot" };
    readonly Dictionary<uint, Opened> _open = [];
    readonly Dictionary<uint, Queue<string>> _searches = [];
    readonly Lock _lock = new();
    uint _last = 0x100;

    protected override Task<ResultReadBytes> OnReadIgIoAsync(AmsAddress sender, uint invokeId, uint indexGroup, uint indexOffset, int readLength, CancellationToken cancel)
    {
        if (indexGroup != State) return base.OnReadIgIoAsync(sender, invokeId, indexGroup, indexOffset, readLength, cancel);
        if (indexOffset != 0) return Task.FromResult(ResultReadBytes.CreateError(AdsErrorCode.DeviceInvalidOffset));
        if (readLength < 16) return Task.FromResult(ResultReadBytes.CreateError(AdsErrorCode.DeviceInvalidSize));
        var b = new byte[16];
        BinaryPrimitives.WriteUInt16LittleEndian(b, fixture.AdsState);
        BinaryPrimitives.WriteUInt16LittleEndian(b.AsSpan(2), fixture.DeviceState);
        BinaryPrimitives.WriteUInt16LittleEndian(b.AsSpan(4), 7); // restarts
        (b[6], b[7]) = ((byte)fixture.DeviceVersion.Version, (byte)fixture.DeviceVersion.Revision);
        BinaryPrimitives.WriteUInt16LittleEndian(b.AsSpan(8), (ushort)fixture.DeviceVersion.Build);
        return Task.FromResult(ResultReadBytes.CreateSuccess(b));
    }

    protected override Task<ResultReadWriteBytes> OnReadWriteIgIoAsync(AmsAddress sender, uint invokeId, uint indexGroup, uint indexOffset, int readLength, ReadOnlyMemory<byte> writeData, CancellationToken cancel)
    {
        if (indexGroup is < Open or > Find) return base.OnReadWriteIgIoAsync(sender, invokeId, indexGroup, indexOffset, readLength, writeData, cancel);
        AdsErrorCode code;
        byte[] answer = [];
        lock (_lock)
            code = indexGroup switch
            {
                Open => OpenFile(indexOffset, readLength, writeData.Span, out answer),
                Close => _open.Remove(indexOffset) ? AdsErrorCode.NoError : AdsErrorCode.DeviceInvalidOffset,
                Read => ReadFile(indexOffset, readLength, out answer),
                Write => WriteFile(indexOffset, writeData),
                Delete => DeleteFile(indexOffset, writeData.Span),
                Rename => RenameFile(indexOffset, writeData.Span),
                Find => FindFile(indexOffset, readLength, writeData.Span, out answer),
                _ => AdsErrorCode.DeviceServiceNotSupported,
            };
        return Task.FromResult(code == AdsErrorCode.NoError ? ResultReadWriteBytes.CreateSuccess(answer) : ResultReadWriteBytes.CreateError(code));
    }

    /// <summary>The name of a file from the bytes of a path and the root in the upper half of the mode. Null when it leads nowhere.</summary>
    static string? Name(uint root, ReadOnlySpan<byte> path)
    {
        if (path.Length is 0 or > 255 || path.ContainsAnyExceptInRange((byte)0x20, (byte)0x7E)) return null;
        var parts = new List<string>(root == 4 ? ["boot"] : []);
        foreach (var part in Encoding.ASCII.GetString(path).Replace('/', '\\').Split('\\', StringSplitOptions.RemoveEmptyEntries))
            if (part == "..") { if (parts.Count > 0) parts.RemoveAt(parts.Count - 1); }
            else if (part != ".") parts.Add(part);
        return string.Concat(parts.Select(p => '\\' + p));
    }

    // AdsLib and ads-rs send 0 for the root, which the documentation does not have.
    static bool Root(uint mode) => mode >> 16 is 0 or 1 or 4;

    static string Parent(string name) => name[..Math.Max(0, name.LastIndexOf('\\'))];

    uint Number() { do _last = _last == 0xFFFF ? 0x101 : _last + 1; while (_open.ContainsKey(_last) || _searches.ContainsKey(_last)); return _last; }

    bool InUse(Stored file) => _open.Values.Any(o => o.File == file);

    AdsErrorCode OpenFile(uint offset, int readLength, ReadOnlySpan<byte> path, out byte[] answer)
    {
        answer = [];
        var mode = (Mode)(offset & 0xFFFF) & ~Mode.EnsureDirectory;
        if (!Root(offset) || (mode & ~Mode.Plus) is not (Mode.Read | Mode.Binary or Mode.Write | Mode.Binary or Mode.Append | Mode.Binary)) return AdsErrorCode.DeviceInvalidOffset;
        if (readLength < 4) return AdsErrorCode.DeviceInvalidSize;
        if (_open.Count >= MostOpen) return AdsErrorCode.DeviceNoMoreHandles;
        if (Name(offset >> 16, path) is not { } name || !_directories.Contains(Parent(name))) return AdsErrorCode.DeviceNotFound;
        if (_directories.Contains(name)) return AdsErrorCode.DeviceInvalidAccess;
        var reads = mode.HasFlag(Mode.Read);
        if (!_files.TryGetValue(name, out var file))
        {
            if (reads) return AdsErrorCode.DeviceNotFound;
            _files[name] = file = new Stored();
        }
        else if (!reads && InUse(file) || _open.Values.Any(o => o.File == file && o.Writes)) return AdsErrorCode.DeviceBusy;
        var plus = mode.HasFlag(Mode.Plus);
        if (mode.HasFlag(Mode.Write)) (file.Data, file.Changed) = ([], DateTime.UtcNow);
        var handle = Number();
        _open[handle] = new Opened(file, reads || plus, !reads || plus, mode.HasFlag(Mode.Append));
        BinaryPrimitives.WriteUInt32LittleEndian(answer = new byte[4], handle);
        return AdsErrorCode.NoError;
    }

    AdsErrorCode ReadFile(uint handle, int readLength, out byte[] answer)
    {
        answer = [];
        if (!_open.TryGetValue(handle, out var o)) return AdsErrorCode.DeviceInvalidOffset;
        if (!o.Reads) return AdsErrorCode.DeviceInvalidAccess;
        answer = o.File.Data.AsSpan(Math.Min(o.At, o.File.Data.Length))[..Math.Min(readLength, Math.Max(0, o.File.Data.Length - o.At))].ToArray();
        o.At += answer.Length;
        return AdsErrorCode.NoError;
    }

    AdsErrorCode WriteFile(uint handle, ReadOnlyMemory<byte> data)
    {
        if (!_open.TryGetValue(handle, out var o)) return AdsErrorCode.DeviceInvalidOffset;
        if (!o.Writes) return AdsErrorCode.DeviceInvalidAccess;
        var at = o.AtEnd ? o.File.Data.Length : o.At;
        var end = Math.Max(at + data.Length, o.File.Data.Length);
        if (_files.Values.Sum(f => (long)f.Data.Length) - o.File.Data.Length + end > MostBytes) return AdsErrorCode.DeviceNoMemory;
        var bytes = o.File.Data;
        Array.Resize(ref bytes, end);
        data.Span.CopyTo(bytes.AsSpan(at));
        (o.File.Data, o.File.Changed, o.At) = (bytes, DateTime.UtcNow, at + data.Length);
        return AdsErrorCode.NoError;
    }

    AdsErrorCode DeleteFile(uint offset, ReadOnlySpan<byte> path)
    {
        if (!Root(offset) || ((Mode)(offset & 0xFFFF) & ~(Mode.Read | Mode.EnableDirectory)) != 0) return AdsErrorCode.DeviceInvalidOffset;
        if (Existing(offset >> 16, path, out var name, out var file) is var code and not AdsErrorCode.NoError) return code;
        if (InUse(file!)) return AdsErrorCode.DeviceBusy;
        _files.Remove(name!);
        return AdsErrorCode.NoError;
    }

    AdsErrorCode Existing(uint root, ReadOnlySpan<byte> path, out string? name, out Stored? file)
    {
        (name, file) = (Name(root, path), null);
        if (name == null) return AdsErrorCode.DeviceNotFound;
        if (_directories.Contains(name)) return AdsErrorCode.DeviceInvalidAccess;
        return _files.TryGetValue(name, out file) ? AdsErrorCode.NoError : AdsErrorCode.DeviceNotFound;
    }

    AdsErrorCode RenameFile(uint offset, ReadOnlySpan<byte> data)
    {
        if (!Root(offset) || ((Mode)(offset & 0xFFFF) & ~(Mode.EnableDirectory | Mode.Overwrite)) != 0) return AdsErrorCode.DeviceInvalidOffset;
        // Two paths, each with a zero byte at its end, and nothing after them.
        var middle = data.IndexOf((byte)0);
        if (middle < 0 || data[(middle + 1)..].IndexOf((byte)0) != data.Length - middle - 2) return AdsErrorCode.DeviceInvalidData;
        if (Existing(offset >> 16, data[..middle], out var from, out var file) is var code and not AdsErrorCode.NoError) return code;
        if (Name(offset >> 16, data[(middle + 1)..^1]) is not { } to || !_directories.Contains(Parent(to))) return AdsErrorCode.DeviceNotFound;
        if (_directories.Contains(to)) return AdsErrorCode.DeviceInvalidAccess;
        if (InUse(file!)) return AdsErrorCode.DeviceBusy;
        if (_files.TryGetValue(to, out var other) && other != file)
        {
            if (!((Mode)offset).HasFlag(Mode.Overwrite)) return AdsErrorCode.DeviceExists;
            if (InUse(other)) return AdsErrorCode.DeviceBusy;
        }
        _files.Remove(from!);
        _files.Remove(to);
        _files[to] = file!;
        return AdsErrorCode.NoError;
    }

    AdsErrorCode FindFile(uint offset, int readLength, ReadOnlySpan<byte> pattern, out byte[] answer)
    {
        answer = [];
        if (readLength < EntryLength - 2) return AdsErrorCode.DeviceInvalidSize; // AdsLib leaves the padding out
        var handle = offset;
        if (pattern.Length > 0)
        {
            if (offset is not (1 or 4)) return AdsErrorCode.DeviceInvalidOffset; // the root, not shifted here
            if (_searches.Count >= MostOpen) return AdsErrorCode.DeviceNoMoreHandles;
            if (Name(offset, pattern) is not { } name) return AdsErrorCode.DeviceNotFound;
            var (directory, last) = (Parent(name), name[Math.Min(name.Length, name.LastIndexOf('\\') + 1)..]);
            // Windows lists the directory itself and the one above it, too.
            IEnumerable<string> names = _directories.Concat(_files.Keys).Where(n => n != "" && Parent(n).Equals(directory, StringComparison.OrdinalIgnoreCase));
            var found = last.AsSpan().ContainsAny('*', '?')
                ? (_directories.Contains(directory) ? new[] { directory + @"\.", directory + @"\.." } : []).Concat(names).Where(n => Matches(last, n[(n.LastIndexOf('\\') + 1)..]))
                : names.Where(n => n.Equals(name, StringComparison.OrdinalIgnoreCase));
            _searches[handle = Number()] = new Queue<string>(found);
        }
        if (!_searches.TryGetValue(handle, out var search)) return AdsErrorCode.DeviceInvalidOffset;
        if (!search.TryDequeue(out var next))
        {
            _searches.Remove(handle);
            return AdsErrorCode.DeviceNotFound;
        }
        answer = Entry(handle, next).AsSpan(0, Math.Min(EntryLength, readLength)).ToArray();
        return AdsErrorCode.NoError;
    }

    /// <summary>A handle and a WIN32_FIND_DATAA, in which the high half of the size comes first.</summary>
    byte[] Entry(uint handle, string name)
    {
        var b = new byte[EntryLength];
        var isFile = _files.TryGetValue(name, out var file);
        BinaryPrimitives.WriteUInt32LittleEndian(b, handle);
        BinaryPrimitives.WriteUInt32LittleEndian(b.AsSpan(4), isFile ? 0x20u : 0x10u);
        for (var at = 8; at <= 24; at += 8) BinaryPrimitives.WriteInt64LittleEndian(b.AsSpan(at), (file?.Changed ?? DateTime.UnixEpoch).ToFileTimeUtc());
        BinaryPrimitives.WriteInt32LittleEndian(b.AsSpan(36), file?.Data.Length ?? 0);
        Encoding.ASCII.GetBytes(name.AsSpan(name.LastIndexOf('\\') + 1), b.AsSpan(48, 259));
        return b;
    }

    static bool Matches(string pattern, string name) =>
        pattern == "*.*" || System.IO.Enumeration.FileSystemName.MatchesSimpleExpression(pattern, name, ignoreCase: true);
}
