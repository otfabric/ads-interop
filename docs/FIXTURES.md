# Fixtures

A fixture describes the ADS device a server plays: `fixtures/<name>/fixture.json` ([schema](../fixtures/schema/ads-fixture.schema.json)). `print-fixture` prints the one in the image, so a consumer needs no copy.

`baseline` is what a server has without `--fixture`. Its AMS NetID is 192.0.2.10.1.1, from the documentation range, and its ADS port 25000. It has the symbols of these types:

- BOOL, BYTE, SINT, INT, UINT, DINT, UDINT, LINT, REAL, LREAL
- STRING(80), WSTRING(20)
- an array, a structure, an enumeration and an alias
- `Main.scratchDint` and `Main.scratchString`, to write to, and `Main.watched`, for notifications

`methods` is for calls (`call`), at the same address. It has a function block, `Main.block`, with these methods:

| Method | What it shows |
|---|---|
| `Mixed` | BOOL, LREAL and INT one after the other, in and out: padding would show |
| `Interleaved` | Outputs declared between the inputs |
| `Text` | Strings, with text that is not ASCII |
| `Structure` | A structure in and out, behind a value of one byte |
| `Lists` | An array in, one out, and one as the return value |
| `Exchange` | A VAR_IN_OUT, `total`, which is an input and an output, in front of an output |
| `Nothing` | No inputs, no outputs, no return value |

`calls` lists the arguments a method accepts and its answer to them. A server refuses any other arguments with an ADS error. A function block is described as a structure here, without the hidden bytes that TwinCAT puts in front of the members.

`transactions` and `transactions-other-layout` are for transactions, which a program in the server applies: see [TRANSACTIONS.md](TRANSACTIONS.md). A function block with a `program` has no recorded calls. A method with an empty `calls` refuses every call.

`files` is `baseline` with one symbol, for the cases that write files: see [FILES.md](FILES.md). The fixture has no files in it.

`types` has every elementary type at a limit, to read and to write: `Types.lint` starts with the lowest LINT. It also has an enumeration on INT, arrays with a negative bound and with two dimensions, a structure in a structure, and an array of structures. `TwinCAT_SystemInfoVarList._AppInfo` has only the counter that some clients ask for when they connect. A server can leave the fixture out: `fixtures` in its capabilities says what it has.

`shapes` is for the clients of the references only: **no server here can play it**, because none can declare these types, so no adapter has it in `fixtures`. A consumer plays it with its own server and has the adapters read and write it. `print-fixture shapes` prints it. It has:

- `Shapes.union`, a union of four members. `value` has all of them, and they are the same bytes
- `Shapes.bits`, a structure with members of the type BIT. BITs in a row share bytes, the first one in the lowest bit
- VARIANTs. `value` has the type and the value, or is null for an empty one. The bytes are not in the fixture: Beckhoff documents no format for them
- `Shapes.drive`, a function block with a property, `speed`. A property has a value of its own, and no bytes in the function block

## Rules

- `value` is the initial value. Values are little-endian and strings end with a null; STRING is Latin-1 and WSTRING UTF-16.
- The members of a structure have natural alignment, the default of TwinCAT 3. The server cannot declare padding at the end of a structure, so a fixture must not need it.
- Symbols are in index group 0x4020 (16416), in the order of the file and without gaps from offset 0.
- Numbers in `value` stay within what a double holds exactly, so that every JSON parser reads them. `types` is the exception: a consumer must read its integers with 64 bits.

`scripts/fixture.py data <symbol>` prints the expected bytes of a symbol, and `scripts/fixture.py calls` those of every call: the inputs, and the return value with the outputs. They follow one another without padding, which Beckhoff does not document: see [COMPATIBILITY.md](COMPATIBILITY.md#method-calls).
