# Transactions

The fixture `transactions` has a PLC program that takes a set of values with one method call, and assigns all of them or none in a later cycle. It is for clients of the contract that [ADR 0007 of go-ads](https://github.com/otfabric/go-ads/blob/main/docs/adr/0007-plc-side-transactions.md) describes.

**This contract is not from Beckhoff**, and version 0 of it is an experiment. The program here is C# in the server of beckhoff-dotnet. It is no PLC code, and nothing here shows how TwinCAT behaves: when a method runs, what an online change does to a call or to a record, and how a program knows that its memory is new.

## What is independent

| Part | Code |
|---|---|
| States, records and generations | [Transactions.cs](../adapters/beckhoff-dotnet/src/Transactions.cs), written from the ADR and this page. It shares no code with the Go model of go-ads |
| Bytes of calls and results on the server | Beckhoff's .NET packages |
| Clients in the scenarios | ads-client, and Beckhoff's .NET packages |
| Expected values and digests | [fixture.py](../scripts/fixture.py) and [transactions.py](../scripts/transactions.py) |

The contract and this program have the same maintainer, so an ambiguity in the contract can be read the same way twice. That the ads-client library and the program agree shows that the calls can be made with other libraries. It is no second reading of the rules.

## Methods

All are methods of `Main.recipe`. Members and parameters follow one another without padding, except in the values, which have the layout of every structure here ([FIXTURES.md](FIXTURES.md)). Numbers are little-endian.

| Method | Input | Result |
|---|---|---|
| `Describe` | | `ST_TransactionDescription` |
| `Submit` | `identity`, `values : ST_Recipe` | `ST_TransactionReply` |
| `Status` | `identity` | `ST_TransactionReply` |
| `Cancel` | `identity` | `ST_TransactionReply` |

`ST_TransactionIdentity`, 92 bytes:

| Offset | Member | Meaning |
|---|---|---|
| 0 | `version : UDINT` | Of the contract: 0 |
| 4 | `schema`, 16 bytes | Constant of the program that names the structure of the values: `ads-interop-rec1` in ASCII |
| 20 | `generation`, 16 bytes | From `Describe` |
| 36 | `id`, 16 bytes | Random, made by the client |
| 52 | `onlineChanges : UDINT` | `TwinCAT_SystemInfoVarList._AppInfo.OnlineChangeCnt` when the values were converted |
| 56 | `timestamp : UDINT` | `TwinCAT_SystemInfoVarList._AppInfo.AppTimestamp` at that moment |
| 60 | `digest`, 32 bytes | SHA-256 of the bytes of `values` |

`ST_TransactionReply`, 100 bytes: `answer`, `state`, `reason` and `flags` of one byte each, `reserved : UDINT` (0), and the identity of the record from offset 8. Without a record, everything after `answer` is 0.

| `answer` | Meaning |
|---|---|
| 1 | The record |
| 2 | No record, in the current generation. To `Status` only |
| 3 | Refused: the identifier has a record with another identity, which is in the reply |
| 4 | Refused: another generation |
| 5 | Refused: the program has no generation |
| 6, 7 | Refused: another version, another schema |
| 8 | Refused: the generation is about to end. To `Submit` only |
| 9 | Refused: no free record |

`state` is 1 pending, 2 applied, 3 rejected, 4 cancelled. `reason` is only for rejected: 1 another revision, 2 a value is not acceptable, 3 a restart. Bit 0 of `flags` is for a pending record that is to be cancelled.

`ST_TransactionDescription`, 52 bytes: `version`, `schema`, `generation`, `flags` (bit 0: about to end), `records`, `freeForSubmit`, `freeForCancel`.

The order in which the program looks is part of the contract. The first that fits is the answer:

| | `Submit`, `Cancel` | `Status` |
|---|---|---|
| 1 | No generation: 5 | A record of the identifier, in the current generation or the one before it: 1 or 3 |
| 2 | Not the current generation: 4 | No generation: 5 |
| 3 | A record of the identifier: 1 or 3, also when the generation is about to end | Not the current generation: 4, also for the one before it |
| 4 | Another version: 6. Another schema: 7 | 2 |
| 5 | About to end: 8, to `Submit` only | |
| 6 | No free record: 9 | |
| 7 | `Submit` with another revision: 1, with a record that is rejected | |
| 8 | 1, with a new record: pending for `Submit`, cancelled for `Cancel` | |

## The program

- `ST_Recipe` is `enabled : BOOL`, `speed : DINT`, `ratio : LREAL`, `name : STRING(15)`. The values go to `Main.active`. A `speed` that is not 0 to 1000 is not acceptable.
- It keeps 8 records, 2 of them for `Cancel` only. It has one cycle every 10 ms, and decides about one transaction in each.
- A generation has the records of the one before it, for `Status` only.
- `Main.log` tells what happened, whatever the client says: how many `Submit` calls arrived, how many transactions were applied, the identity in the last `Submit`, and the SHA-256 that the server computed from the values that arrived. The program itself does not compare that with the digest in the identity: the contract does not ask for it.

Clients can write to the three variables below and to nothing else: `Main.active`, `Main.log`, the counter of online changes and the time of the build answer ADS error 1827 (0x723), and so do their members. So what a test reads there is what the program did. With a real program that would not be so.

A test controls it with ordinary writes:

| Variable | Effect |
|---|---|
| `Test.hold : BOOL` | While it is TRUE, there are no cycles: what is pending stays so |
| `Test.command : UDINT` | Each write does one thing: 1 online change (the counter goes up), 2 restart with the records, 3 restart without them, 4 restart without a generation, 5 end the generation, 6 lose the answer to the next call: it is carried out, and nothing is sent |
| `Test.fault : UDINT` | Until it is 0 again, answers are wrong as below |

| Fault | Replies of `Submit`, `Status` and `Cancel` | `Describe` |
|---|---|---|
| 1 | One bit of the digest is another | |
| 2 | State 9 | |
| 3 | Rejected without a reason | |
| 4 | No record, also to `Submit` and `Cancel` | |
| 5 | A refusal, with a record | |
| 6 | | More free records than there are |
| 7 | | Version 1 |
| 8 | An unknown flag | An unknown flag |

An online change here changes the counter only. It does not change the symbol version, the handles or any type, which on a device can all change.

## Contracts that do not fit

A client has to refuse these before it submits anything. Their methods answer every call with an ADS error.

| Block | What is wrong |
|---|---|
| `Broken.withoutCancel` | No method `Cancel` |
| `Broken.valuesFirst` | The inputs of `Submit` are the other way round |
| `Broken.extraOutput` | `Submit` has an output too |
| `Broken.valuesNumber` | The values are a DINT and no structure |
| `Broken.otherResult` | `Status` returns an identity |

The fixture `transactions-other-layout` has the same names and sizes, but `timestamp` before `onlineChanges` in the identity. Only a comparison of the members shows it.

Wrong data type IDs, flags for addresses and two methods with one name are not here: the package makes its description itself, and does not offer them.

## Scenarios

`make matrix` runs [transactions.py](../scripts/transactions.py) with every client that has `call`. Each scenario has a server of its own.

| Scenario | What it shows |
|---|---|
| `applied` | Submitted, pending, applied; the variables have the values |
| `digest-of-sent-bytes` | The digest that the server computed is that in the identity, and that of an encoder that neither side uses |
| `rejected` | One value of four is not acceptable, and none is assigned |
| `duplicate` | The same `Submit` again changes nothing. With another digest, revision, schema or version it is refused, and the record stays |
| `refused` | A refusal leaves no record: the right `Submit` is accepted afterwards |
| `answers-without-a-record` | The order of the answers above, while a generation ends, after it, and without one |
| `protected` | No write by name or address changes `Main.active`, `Main.log`, the revision or a member of them |
| `lost-answer` | The answer to `Submit` is lost, the client times out, and `Status` with the stored identity tells that it was applied |
| `cancel` | Before the submission, and while it is pending |
| `online-change` | Between preparing and submitting, and between submitting and applying |
| `restart-with-records`, `restart-without-records`, `restart-without-generation` | What is known afterwards, and that nothing is applied |
| `rollover` | The generation ends after the last pending transaction, and its records can still be read |
| `capacity` | No room for `Submit`, then none for `Cancel`, and no record is dropped |
| `contradictions` | Each fault changes an answer, and ends |
