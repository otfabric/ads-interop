# Compatibility

What `make matrix` checks: every client against every server, with the cases of [tests/cases.tsv](../tests/cases.tsv), those of [tests/method-cases.tsv](../tests/method-cases.tsv) with the fixture `methods`, and the scenarios of [TRANSACTIONS.md](TRANSACTIONS.md). CI runs it on linux/amd64 and linux/arm64. The expected bytes come from [scripts/fixture.py](../scripts/fixture.py), which shares no code with an adapter.

## Versions

| Adapter | Upstream | Version |
|---|---|---|
| beckhoff-dotnet | Beckhoff.TwinCAT.Ads packages | 8.0.123 |
| adslib | Beckhoff/ADS | v113.0.33 |
| ads-rs | ads crate | 0.4.4 |
| ads-client | ads-client | 2.2.0 |
| ads-async | ads-async | 0.3.1 |

## Results by server

Each table leaves out what the client or the server does not declare ([CAPABILITIES.md](CAPABILITIES.md)).

| Client | beckhoff-dotnet server | ads-async server | ads-rs server |
|---|---|---|---|
| beckhoff-dotnet | all | `state`, `read-raw`, `sum-read`; not by name | all but `sum-read` |
| adslib | all but `symbols` | all | all |
| ads-rs | all but `notify` | all but `sum-read` | all |
| ads-client | all | all but a sum read with a failing item | all but `sum-read` |

The client and server of beckhoff-dotnet come from the same packages, and so do those of ads-rs: those two pairs are no independent evidence. No TwinCAT runtime was tested.

## Sum commands

| Command | Server | Independent clients that pass |
|---|---|---|
| 0xF080 read, every item succeeds | ads-async | beckhoff-dotnet, ads-client |
| 0xF080 read, one item fails | none | none |
| 0xF081 write, with and without a failing item | ads-rs | beckhoff-dotnet, ads-client |
| 0xF082 read-write, with and without a failing item | ads-rs | beckhoff-dotnet, ads-client |
| 0xF083 read, with and without a failing item | ads-rs | none: only its own client uses this command |
| 0xF084 read, 0xF085 and 0xF086 notifications | not checked | not checked |

The server of ads-rs implements 0xF085 and 0xF086 as well, but the contract has no client operation for them.

In 0xF083 and 0xF082 the answer starts with an error and a length for each item. For an item that failed, the server of ads-rs gives the length asked for and zeros in 0xF083, and the length 0 in 0xF082. A client must take the position of the next item from the lengths in the answer. Whether TwinCAT does the same is not known here.

## Method calls

| Case | Server | Independent clients that pass |
|---|---|---|
| Mixed sizes, outputs between inputs, strings, a structure, a method without parameters | beckhoff-dotnet | ads-client |

So two independent implementations agree that the inputs follow one another in the order of the declaration, without padding, and that the result is the return value followed by the outputs, in the same way. Both are written for TwinCAT, but **no TwinCAT runtime was tested**, and Beckhoff publishes no layout.

Seen with the server of beckhoff-dotnet, by sending bytes that no client here sends:

- It calls the application when the input has the wrong layout or is longer than declared. With padding between the values, the method got wrong values and the answer was a success.
- It calls the application before it looks at the length that the client asked for, and sends more than that.
- When it cannot encode the result, the answer is ADS error 1, and the method did run. So an ADS error does not say that a method did not run.

## Transactions

| Scenarios | Server | Independent clients that pass |
|---|---|---|
| All 16 of [TRANSACTIONS.md](TRANSACTIONS.md#scenarios) | beckhoff-dotnet, with a program written here | ads-client |

This is a contract of go-ads and not of Beckhoff. The scenarios show that a second implementation of its rules exists and that other libraries can call it, **not that it works with TwinCAT**.

The server of beckhoff-dotnet describes an array in a structure as a type with a name of its own, such as `ARRAY [0..15] OF BYTE`, and gives the member and every structure in a parameter or result the data type 0. A client that compares descriptions has to accept that.

## UDP

| Operation | Server | Independent clients that pass |
|---|---|---|
| `identify` | ads-rs | adslib, ads-async |
| `add-route`, accepted | ads-rs | adslib, ads-async |
| `add-route`, wrong password | ads-rs | adslib |

The client of ads-async has only these two operations, so the tables above leave it out.

## Known differences

[tests/known-differences.tsv](../tests/known-differences.tsv) lists them with the exact answer that is expected. They never count as passes, and one that no longer reproduces fails the run.

- **`adslib-old-upload-info`**: AdsLib asks for the size of the symbol list with index group 0xF00C. The .NET server answers 1793 and has 0xF00F only, which the other clients use.
- **`dotnet-server-notification-length`**: in a notification, the .NET server's stream length is 4 less than the bytes that follow it: 22 for one sample of 2 bytes, where 26 bytes follow. It leaves out the stamp count. ads-rs compares the length with the frame and drops the notification without an error; the other clients do not mind.
- **`dotnet-client-needs-symbol-list`**: before the .NET client gets a handle by name, it asks for the size of the symbol list (0xF00F). The server of ads-async has no symbol list and answers 1796 (0x704), so the client reads and writes nothing by name.
- **`ads-async-one-error-for-all`**: when an item of a sum read fails, ads-async answers the whole command with that error. The clients expect an error for each item.
- **`ads-async-no-sum-read-ex`**: ads-async has no 0xF083, the sum read of the ads-rs client, and answers 1792 (0x700).
- **`ads-rs-only-sum-read-ex`**: the server of ads-rs has no 0xF080, the sum read of the other clients, and answers 1794 (0x702).
- **`ads-async-refusal-layout`**: ads-rs and AdsLib read a refused route as a status tag of 4 bytes, and that is what the server here sends. ads-async knows other bytes for a wrong password, which pyads and a recording of PLC4X have too: `0100 0004 07000000`, a tag that claims 1024 bytes. AdsLib and ads-rs would not read those as a refusal. Which form a TwinCAT version sends is not known here.

Seen as well, with a client that is not an adapter: the .NET server keeps the notifications of a client whose connection closed, and sends them to the next connection from the same AMS address. A consumer should delete its notifications, and ignore handles it does not know.
