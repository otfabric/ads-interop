// SPDX-License-Identifier: MIT
using System.Buffers.Binary;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;

namespace AdsInterop;

/// <summary>
/// The PLC program of docs/TRANSACTIONS.md: it takes a set of values with one
/// call, and assigns all of them or none in a later cycle. The package does the
/// calls; the states are written here, from that document.
///
/// A real program has a task and methods that run at different moments. Here one
/// lock is around each cycle and each call, so neither sees half of the other.
/// </summary>
sealed class TransactionProgram
{
    enum State : byte { None, Pending, Applied, Rejected, Cancelled }
    enum Reason : byte { None, Revision, Values, Restart }
    enum Answer : byte { Record = 1, NoRecord, OtherIdentity, Generation, NoGeneration, Version, Schema, Closing, Full }

    // Writing one of these to <controls>.command does it.
    enum Command : uint { OnlineChange = 1, RestartWithRecords, RestartWithoutRecords, RestartWithoutGeneration, EndGeneration, LoseNextAnswer }

    // What is written to <controls>.fault makes the answers wrong until it is 0.
    enum Fault : uint { OtherDigest = 1, UnknownState, RejectedWithoutReason, NoRecordForAll, RefusalWithRecord, MoreFreeThanRecords, OtherVersion, UnknownFlag }

    sealed class Record(byte[] identity, byte[]? values)
    {
        public readonly byte[] Identity = identity;
        public byte[]? Values = values;
        public State State = values == null ? State.Cancelled : State.Pending;
        public Reason Reason;
        public bool CancelRequested;

        public void Settle(State state, Reason reason = Reason.None) => (State, Reason, CancelRequested, Values) = (state, reason, false, null);
    }

    // The identity: version, schema, generation, identifier, count of online
    // changes, time of the build, digest.
    const int IdentitySize = 92;
    static ReadOnlySpan<byte> SchemaOf(byte[] identity) => identity.AsSpan(4, 16);
    static ReadOnlySpan<byte> GenerationOf(byte[] identity) => identity.AsSpan(20, 16);
    static ReadOnlySpan<byte> RevisionOf(byte[] identity) => identity.AsSpan(52, 8);
    static string KeyOf(byte[] identity) => Convert.ToHexString(identity.AsSpan(36, 16));

    const string AppInfo = "TwinCAT_SystemInfoVarList._AppInfo.";

    public string Type { get; }
    readonly Lock _lock;
    readonly Dictionary<string, byte[]> _variables;
    readonly byte[] _schema, _active, _log;
    readonly string _controls;
    readonly int _capacity, _reserved, _checked, _minimum, _maximum;

    byte[]? _generation = RandomNumberGenerator.GetBytes(16);
    Dictionary<string, Record> _records = [];
    (byte[] Generation, Dictionary<string, Record> Records)? _previous;
    bool _closing, _loseNext;

    public TransactionProgram(string type, JsonElement definition, Fixture fixture, Dictionary<string, byte[]> variables, Lock guard)
    {
        (Type, _lock, _variables) = (type, guard, variables);
        _schema = Convert.FromHexString(definition.GetProperty("schema").GetString()!);
        var target = definition.GetProperty("target").GetString()!;
        _active = variables[target];
        _log = variables[definition.GetProperty("log").GetString()!];
        _controls = definition.GetProperty("controls").GetString()!;
        (_capacity, _reserved) = (definition.GetProperty("records").GetInt32(), definition.GetProperty("reservedForCancel").GetInt32());
        var accept = definition.GetProperty("accept");
        (_minimum, _maximum) = (accept.GetProperty("minimum").GetInt32(), accept.GetProperty("maximum").GetInt32());
        var values = (TwinCAT.Ads.TypeSystem.StructType)fixture.Symbols.Single(s => s.Name == target).Type;
        _checked = values.Members.Single(m => m.InstanceName == accept.GetProperty("member").GetString()).Offset;
    }

    Span<byte> OnlineChanges => _variables[AppInfo + "OnlineChangeCnt"];
    uint Control(string name) => BinaryPrimitives.ReadUInt32LittleEndian(_variables[$"{_controls}.{name}"]);

    byte[] Revision() => [.. OnlineChanges, .. _variables[AppInfo + "AppTimestamp"]];

    static void Count(Span<byte> number) => BinaryPrimitives.WriteUInt32LittleEndian(number, BinaryPrimitives.ReadUInt32LittleEndian(number) + 1);

    // ---- the task ----------------------------------------------------------

    public async Task Run(CancellationToken stop)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromMilliseconds(10));
        try
        {
            while (await timer.WaitForNextTickAsync(stop)) lock (_lock) if (_variables[$"{_controls}.hold"][0] == 0) Cycle();
        }
        catch (OperationCanceledException) { }
    }

    /// <summary>One cycle: it decides about one transaction, or ends a generation in which all are decided.</summary>
    void Cycle()
    {
        if (_records.Values.FirstOrDefault(r => r.State == State.Pending) is { } record) Decide(record);
        else if (_closing) Begin(keep: true);
    }

    void Decide(Record record)
    {
        if (record.CancelRequested) { record.Settle(State.Cancelled); return; }
        if (!RevisionOf(record.Identity).SequenceEqual(Revision())) { record.Settle(State.Rejected, Reason.Revision); return; }
        // Everything that can fail comes before the first assignment.
        var speed = BinaryPrimitives.ReadInt32LittleEndian(record.Values.AsSpan(_checked));
        if (record.Values!.Length != _active.Length || speed < _minimum || speed > _maximum) { record.Settle(State.Rejected, Reason.Values); return; }
        record.Values.CopyTo(_active.AsSpan());
        Count(_log.AsSpan(4));
        record.Settle(State.Applied);
    }

    void Begin(bool keep)
    {
        _previous = keep && _generation != null ? (_generation, _records) : null;
        (_generation, _records, _closing) = (RandomNumberGenerator.GetBytes(16), [], false);
    }

    /// <summary>Whether a client may write a variable: the controls only. What the program did is in the others.</summary>
    public bool Writable(string name) =>
        new[] { "hold", "command", "fault" }.Any(c => name.Equals($"{_controls}.{c}", StringComparison.OrdinalIgnoreCase));

    // ---- the controls of a test ----------------------------------------------

    /// <summary>A client wrote a variable. Called with the lock.</summary>
    public void Written(string name)
    {
        if (!name.Equals($"{_controls}.command", StringComparison.OrdinalIgnoreCase)) return;
        switch ((Command)Control("command"))
        {
            case Command.OnlineChange: Count(OnlineChanges); break;
            case Command.RestartWithRecords:
                // None of the values of a pending one was assigned: that is certain here.
                foreach (var r in _records.Values.Where(r => r.State == State.Pending)) r.Settle(State.Rejected, Reason.Restart);
                break;
            case Command.RestartWithoutRecords: Begin(keep: false); break;
            case Command.RestartWithoutGeneration: Begin(keep: false); _generation = null; break;
            case Command.EndGeneration: _closing = _generation != null; break;
            case Command.LoseNextAnswer: _loseNext = true; break;
        }
    }

    /// <summary>Whether the answer to this request gets lost: the first call after the command. Handles are not calls.</summary>
    public bool LosesAnswer(uint indexGroup)
    {
        lock (_lock)
        {
            if (!_loseNext || indexGroup != 0xF005) return false;
            _loseNext = false;
            return true;
        }
    }

    // ---- the methods ---------------------------------------------------------

    public object Call(string method, object[] parameters)
    {
        lock (_lock)
        {
            if (method == "Describe") return From<DescriptionLayout>(Describe());
            var identity = (byte[])parameters[0];
            if (identity.Length != IdentitySize) throw new InvalidDataException($"an identity of {identity.Length} bytes");
            var (answer, record) = method switch
            {
                "Submit" => Submit(identity, (byte[])parameters[1]),
                "Status" => Status(identity),
                "Cancel" => Cancel(identity),
                _ => throw new InvalidDataException(method),
            };
            return From<ReplyLayout>(Reply(answer, record));
        }
    }

    (Answer, Record?) Submit(byte[] identity, byte[] values)
    {
        Count(_log);
        identity.CopyTo(_log, 8);
        SHA256.HashData(values).CopyTo(_log, 8 + IdentitySize);
        if (Refusal(identity, 1 + _reserved) is { } answer) return answer;
        var record = new Record(identity, values);
        if (!RevisionOf(identity).SequenceEqual(Revision())) record.Settle(State.Rejected, Reason.Revision);
        _records[KeyOf(identity)] = record;
        return (Answer.Record, record);
    }

    (Answer, Record?) Cancel(byte[] identity)
    {
        var answer = Refusal(identity, 1);
        if (answer is null) return (Answer.Record, _records[KeyOf(identity)] = new Record(identity, null));
        if (answer is (Answer.Record, { State: State.Pending } record)) record.CancelRequested = true; // the task decides
        return answer.Value;
    }

    (Answer, Record?) Status(byte[] identity)
    {
        foreach (var (generation, records) in new[] { (_generation, _records), (_previous?.Generation, _previous?.Records) })
        {
            if (generation != null && GenerationOf(identity).SequenceEqual(generation) && Found(identity, records!) is { } found) return found;
        }
        // "No record" is only for a generation that a Submit can still arrive in.
        if (_generation == null) return (Answer.NoGeneration, null);
        return (GenerationOf(identity).SequenceEqual(_generation) ? Answer.NoRecord : Answer.Generation, null);
    }

    /// <summary>
    /// What a request gets that makes no record: the record that is there, or
    /// why there will be none. Null when it can make one. The order is part of
    /// the contract. The revision comes last, because it makes a record.
    /// </summary>
    (Answer, Record?)? Refusal(byte[] identity, int needed)
    {
        if (_generation == null) return (Answer.NoGeneration, null);
        if (!GenerationOf(identity).SequenceEqual(_generation)) return (Answer.Generation, null);
        if (Found(identity, _records) is { } found) return found;
        if (BinaryPrimitives.ReadUInt32LittleEndian(identity) != 0) return (Answer.Version, null);
        if (!SchemaOf(identity).SequenceEqual(_schema)) return (Answer.Schema, null);
        if (_closing && needed > 1) return (Answer.Closing, null);
        return _capacity - _records.Count < needed ? (Answer.Full, null) : null;
    }

    static (Answer, Record?)? Found(byte[] identity, Dictionary<string, Record> records) =>
        !records.TryGetValue(KeyOf(identity), out var record) ? null
        : (record.Identity.AsSpan().SequenceEqual(identity) ? Answer.Record : Answer.OtherIdentity, record);

    // ---- the answers -----------------------------------------------------------

    byte[] Reply(Answer answer, Record? record)
    {
        var b = new byte[8 + IdentitySize];
        b[0] = (byte)answer;
        if (record != null)
        {
            (b[1], b[2], b[3]) = ((byte)record.State, (byte)record.Reason, record.CancelRequested ? (byte)1 : (byte)0);
            record.Identity.CopyTo(b, 8);
        }
        switch ((Fault)Control("fault"))
        {
            case Fault.OtherDigest: b[^1] ^= 1; break;
            case Fault.UnknownState: b[1] = 9; break;
            case Fault.RejectedWithoutReason: (b[1], b[2]) = ((byte)State.Rejected, 0); break;
            case Fault.NoRecordForAll: b.AsSpan().Clear(); b[0] = (byte)Answer.NoRecord; break;
            case Fault.RefusalWithRecord: b[0] = (byte)Answer.Generation; break;
            case Fault.UnknownFlag: b[3] |= 0x80; break;
        }
        return b;
    }

    byte[] Describe()
    {
        var b = new byte[52];
        void Put(int at, int value) => BinaryPrimitives.WriteInt32LittleEndian(b.AsSpan(at), value);
        var free = _generation == null ? 0 : _capacity - _records.Count;
        _schema.CopyTo(b, 4);
        _generation?.CopyTo(b, 20);
        Put(36, _closing ? 1 : 0);
        Put(40, _capacity);
        Put(44, Math.Max(0, free - _reserved));
        Put(48, free);
        switch ((Fault)Control("fault"))
        {
            case Fault.MoreFreeThanRecords: Put(48, _capacity + 1); break;
            case Fault.OtherVersion: Put(0, 1); break;
            case Fault.UnknownFlag: Put(36, 0x80); break;
        }
        return b;
    }

    // The package encodes a structure in a result only from a class with its layout.
    static T From<T>(byte[] bytes) where T : class
    {
        if (bytes.Length != Marshal.SizeOf<T>()) throw new InvalidDataException($"{typeof(T).Name} has another size");
        var pinned = GCHandle.Alloc(bytes, GCHandleType.Pinned);
        try { return Marshal.PtrToStructure<T>(pinned.AddrOfPinnedObject())!; }
        finally { pinned.Free(); }
    }

#pragma warning disable CS0649 // set by the marshaller
    [StructLayout(LayoutKind.Sequential, Pack = 8)]
    sealed class IdentityLayout
    {
        public uint version;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)] public byte[]? schema;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)] public byte[]? generation;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)] public byte[]? id;
        public uint onlineChanges;
        public uint timestamp;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 32)] public byte[]? digest;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 8)]
    sealed class ReplyLayout
    {
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 1)] public byte[]? answer;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 1)] public byte[]? state;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 1)] public byte[]? reason;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 1)] public byte[]? flags;
        public uint reserved;
        public IdentityLayout? identity;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 8)]
    sealed class DescriptionLayout
    {
        public uint version;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)] public byte[]? schema;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)] public byte[]? generation;
        public uint flags, records, freeForSubmit, freeForCancel;
    }
#pragma warning restore CS0649
}
