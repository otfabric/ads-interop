# Compatibility

What `make matrix` checks: every client against every server, with the cases of [tests/](../tests). CI runs it on linux/amd64 and linux/arm64, and compares every outcome with the recorded one. The expected bytes come from [scripts/fixture.py](../scripts/fixture.py), which shares no code with an adapter.

[FUNCTIONALITY.md](FUNCTIONALITY.md) has the same results by feature, with what each library has beyond them.

## Versions

<!-- generated: versions -->

| Adapter | Upstream | Version |
|---|---|---|
| beckhoff-dotnet | Beckhoff.TwinCAT.Ads, .SymbolicServer, .SystemServer, .TcpRouter, .ConfigurationProviders | 8.0.123 |
| adslib | Beckhoff AdsLib | v113.0.33-125-g86429369 |
| ads-rs | ads (ads-rs) | 0.4.4 |
| ads-client | ads-client | 2.2.0 |
| ads-async | ads-async | 0.3.1 |
| plc4x | Apache PLC4X, plc4j-driver-ads | 1.0.0 |
| pyads | pyads | 3.6.0 |
| beckhoff-dotnet-mqtt | Beckhoff.TwinCAT.Ads, .AdsOverMqtt, .SymbolicServer, .SystemServer, .TcpRouter, .ConfigurationProviders | 7.0.172 |
| aioads | aioads, with gmqtt | 0.1.0 |

<!-- /generated -->

The pins are those of [versions.yaml](../versions.yaml). adslib is built from a commit after its last release, as git describes it. The last two have ADS over MQTT: see [below](#ads-over-mqtt). beckhoff-dotnet-mqtt has nothing else.

## Results

<!-- generated: results -->

`make matrix` has 312 cases for each of the 32 pairs of a client and a server. Passes and known differences, by server:

| Client | beckhoff-dotnet | ads-rs | ads-async | pyads |
|---|---|---|---|---|
| beckhoff-dotnet | 272, 0 = | 18, 4 | 5, 103 | 92, 11 |
| adslib | 126, 80 | 16, 0 | 74, 55 | 88, 9 |
| ads-rs | 122, 4 | 28, 1 = | 74, 11 | 92, 11 |
| ads-client | 254, 9 | 16, 3 | 75, 56 | 92, 11 |
| ads-async | 172, 35 | 5, 3 | 103, 23 = | 84, 7 |
| plc4x | 104, 81 | 15, 3 | 75, 56 | 92, 11 |
| pyads | 188, 27 | 17, 3 | 117, 14 | 93, 10 |
| aioads | 136, 17 | 9, 3 | 64, 44 | 9, 58 |

`=` marks a pair with the same protocol engine on both sides: it shows that the engine agrees with itself.

| | Cases | Passed | Documented difference | Unsupported | Not tested | Failed | Infrastructure error |
|---|---:|---:|---:|---:|---:|---:|---:|
| `make matrix` | 9984 | 2727 | 763 | 3200 | 3294 | 0 | 0 |
| Share | 100.00 % | 27.31 % | 7.64 % | 32.05 % | 32.99 % | 0.00 % | 0.00 % |

3490 cases were exercised, and 78.14 % of them passed without a documented difference.

<!-- /generated -->

The rest of the cases is not offered by the client or the server ([CAPABILITIES.md](CAPABILITIES.md)). No TwinCAT runtime was tested.

### What is counted

Three things are counted, each by its own rule, and never added up:

<!-- generated: measurements -->

| Measurement | Counting rule | `make matrix` |
|---|---|---|
| Interoperability test results | Every executed adapter pairing | 32 pairs of 8 client adapters and 4 server adapters, 312 cases each |
| Independent protocol engines | Each distinct engine once per role | 7 client engines, 4 server engines |
| Independent verification | Pairings between genuinely different protocol engines | 25 pairs of engines, in 29 of the adapter pairs; 3 adapter pairs have the same engine on both sides |

One engine behind several adapters: Beckhoff AdsLib (clients: adslib, pyads).

The same engine on both sides: ads-async > ads-async, ads-rs > ads-rs, beckhoff-dotnet > beckhoff-dotnet.

<!-- /generated -->

The protocol engine of an adapter is the code that makes and reads the ADS frames. [versions.yaml](../versions.yaml) declares it for each role (`engine`, `engine_client`, `engine_server`), and [functionality/engines.json](functionality/engines.json) has it for every recorded pair, with `sameEngine`.

- **The same engine on both sides** is no independent evidence: beckhoff-dotnet, ads-rs and ads-async with themselves, the client of AdsLib with the test target of AdsLib in [Secure ADS](#secure-ads), and beckhoff-dotnet-mqtt with itself in [ADS over MQTT](#ads-over-mqtt). Such a pair shows that an engine agrees with itself.
- **One engine behind two adapters** counts once: the client of pyads is a binding of AdsLib, so `adslib > X` and `pyads > X` are one pair of engines for the same server X. The two .NET adapters are one engine family, in versions 8 and 7.
- **The server of pyads is an engine of its own**, written in Python. `pyads > pyads` is therefore a pair of different engines, though both adapters carry one name: the client side is AdsLib's C++ code, which the pyads wheel bundles and calls, and the server side is the Python test server of pyads, which shares no protocol code with it. An adapter's name says who packaged it, not which code speaks the protocol. It is the same pair of engines as `adslib > pyads`, so it adds an adapter pair and no pair of engines.
- Wrappers, language bindings and versions of a library that share an engine are all run, and every one of their results is kept: they are valuable compatibility evidence, because a binding or a version can fail where the engine does not. They count once where independent verification is counted.

## Sum commands

| Command | Server | Independent clients that pass |
|---|---|---|
| 0xF080 read, every item succeeds | ads-async, pyads | beckhoff-dotnet, ads-client, plc4x, and pyads with ads-async |
| 0xF080 read, one item fails | none | none |
| 0xF081 write | ads-rs, pyads | beckhoff-dotnet, ads-client, plc4x, pyads, and ads-rs with pyads |
| 0xF081 write, one item fails | ads-rs | beckhoff-dotnet, ads-client, pyads |
| 0xF082 read-write, with and without a failing item | ads-rs | beckhoff-dotnet, ads-client |
| 0xF083 read, with and without a failing item | ads-rs | beckhoff-dotnet |
| 0xF084 read | none | none |
| 0xF085 and 0xF086 notifications | ads-rs | none: only its own client passes |

In 0xF083 and 0xF082 the answer starts with an error and a length for each item. For an item that failed, the server of ads-rs gives the length asked for and zeros in 0xF083, and the length 0 in 0xF082. A client must take the position of the next item from the lengths in the answer. Whether TwinCAT does the same is not known here.

## Method calls

| Case | Server | Independent clients that pass |
|---|---|---|
| Mixed sizes, outputs between inputs, strings, a structure, arrays, a VAR_IN_OUT, a method without parameters | beckhoff-dotnet | ads-client |

So two independent implementations agree that the inputs follow one another in the order of the declaration, without padding, and that the result is the return value followed by the outputs, in the same way. An array has all its elements there, and a VAR_IN_OUT has its value in both. Both are written for TwinCAT, but **no TwinCAT runtime was tested**, and Beckhoff publishes no layout.

Seen with the server of beckhoff-dotnet, by sending bytes that no client here sends:

- It calls the application when the input has the wrong layout or is longer than declared. With padding between the values, the method got wrong values and the answer was a success.
- It calls the application before it looks at the length that the client asked for, and sends more than that.
- When it cannot encode the result, the answer is ADS error 1, and the method did run. So an ADS error does not say that a method did not run.

The documentation of ads-client 2 says that arrays do not work as parameters or as the return value. With `ARRAY` of an elementary type, as here, they do.

## Unions, bits, VARIANTs and properties

No server here can declare them. Seen with a server that has the fixture `shapes`:

| | beckhoff-dotnet | ads-client |
|---|---|---|
| Union | reads all members, reads and writes one | the same |
| Structure with bits | reads it, reads and writes one bit | reads and writes one bit; reading the structure of the fixture fails |
| VARIANT | reads elementary types, a string, an array and an empty one; writes a string and an empty one | not |
| Property of a function block | reads and writes it, and has it in the value of the function block | not: it reads the index group and offset of the entry |

- **beckhoff-dotnet** finds no GUID for an elementary type when it writes a VARIANT, `Cannot determine the type GUID of 'INT'`, also when the table of the device has it.

## Transactions

| Scenarios | Server | Independent clients that pass |
|---|---|---|
| All 16 of [TRANSACTIONS.md](TRANSACTIONS.md#scenarios) | beckhoff-dotnet, with a program written here | ads-client |

This is a contract of go-ads and not of Beckhoff. The scenarios show that a second implementation of its rules exists and that other libraries can call it, **not that it works with TwinCAT**.

The server of beckhoff-dotnet describes an array in a structure as a type with a name of its own, such as `ARRAY [0..15] OF BYTE`, and gives the member and every structure in a parameter or result the data type 0. A client that compares descriptions has to accept that.

## UDP

| Operation | Server | Independent clients that pass |
|---|---|---|
| `identify` | ads-rs | adslib, ads-async, plc4x, pyads |
| `add-route`, accepted | ads-rs | adslib, ads-async, plc4x, pyads |
| `add-route`, wrong password | ads-rs | adslib, plc4x |

## Files

The file services go to the system service, on port 10000. The clients of ads-rs and adslib agree with the server of ads-rs on open, read, write, close and delete. That server is written for the tests of its own client, simulates one file, and gives the same bytes whatever was written. So the pair of adslib and ads-rs shows that both use the same requests, and **not that a file arrives**.

The server of beckhoff-dotnet keeps files ([FILES.md](FILES.md)), and every write of the cases `store.*` is read back:

| What | Clients |
|---|---|
| Write, read back, write something shorter, append, append to a new file, delete | adslib, ads-rs |
| List a directory | adslib (names only), ads-rs |
| Rename, refused when the new name exists, or replacing it | adslib |
| State of the system service (index group 240) | beckhoff-dotnet |

The files of that server are written in this repository, from Beckhoff's documentation and the source of AdsLib. They show that two libraries agree with that reading, and nothing about TwinCAT.

## Services of the system

No server here has the registry, licences, the real-time system, EtherCAT or the logger, so `make matrix` has no case for them. `make smoke` shows that `tool` and `log-messages` run. Seen of `adstool` (86429369) with a server of a consumer:

- `registry export` prints a REG_DWORD with its bytes the other way round. Its own `registry import` sends `dword:12345678` as 78 56 34 12, and `registry export` prints those bytes as `dword:78563412`. Both are little-endian on the wire, so a file that was exported does not have the same number when it is imported.
- `pciscan` ends with the exit code 0 when the device refuses the request. The error is in `messages`.

## Secure ADS

`make secure` runs the cases of the fixture `baseline` over TLS, and then what has to be refused. Its certificates are made for each run.

| Client | Server | Trust | Passes | Known differences |
|---|---|---|---|---|
| beckhoff-dotnet | beckhoff-dotnet | shared CA | 69 | 0 |
| adslib | beckhoff-dotnet | shared CA | 50 | 21 |
| beckhoff-dotnet | adslib, test target | fingerprint | 5 | 0 |
| adslib | adslib, test target | fingerprint | 5 | 0 |

A pair with the same engine on both sides is no independent evidence: beckhoff-dotnet with itself, and the client of AdsLib with the test target of AdsLib. The test target has a state and nothing else, and takes any certificate: it is what Beckhoff wrote for the unit tests of AdsLib, and shows only what a client does. What a server refuses is shown by the .NET router alone.

- Each case of `baseline` has the outcome that it has without TLS, and the run fails when one has another. The four pairs are fixed: an adapter that no longer declares its part fails the run.
- A refusal only counts when it was seen, and for the right reason: what the router says about the connection it rejected, what the test target got, and why the .NET client refuses. AdsLib gives an error code and no reason.
- Without TLS there is no answer on this port. A client with a certificate of another CA gets none, and no client accepts a server of another CA.
- **`adslib-ignores-the-name`**: with a shared CA, AdsLib accepts any certificate of that CA for any address. That is written down in [TlsSocket.cpp](https://github.com/Beckhoff/ADS/blob/86429369ae9ab01c51ab12c551fb72a7a7caa398/AdsLib/standalone/TlsSocket.cpp): devices are mostly addressed by IP, and the CA is taken as enough. The .NET client refuses it. The [manual of Secure ADS](https://download.beckhoff.com/download/document/automation/twincat3/Secure_ADS_EN.pdf) has TwinCAT compare the name, unless a route says `IgnoreCn`. So whoever has a certificate of the CA can take the place of any device for a client of AdsLib.
- No server here accepts a login with a user and a password. The clients of beckhoff-dotnet and adslib have one.
- The .NET router lets a client in by its certificate and does not look at its routes, nor whether the NetID belongs to the certificate.
- No TwinCAT runtime was tested.

## ADS over MQTT

`make mqtt` runs the cases of the fixtures `baseline` and `types` through a broker, the Mosquitto that [versions.yaml](../versions.yaml) pins, and then what happens without a device, a network or the broker.

<!-- generated: mqtt-results -->

| Client | Server | Way | Passes | Known differences | Unsupported by a side | Not tested, for what came before |
|---|---|---|---|---|---|---|
| beckhoff-dotnet-mqtt | beckhoff-dotnet-mqtt | Direct, same engine | 247 | 3 | 18 | 4 |
| aioads | beckhoff-dotnet-mqtt | Direct | 3 | 1 | 0 | 2 |
| aioads | beckhoff-dotnet-mqtt | Through a relay | 135 | 17 | 50 | 64 |

Directly over the broker, the same three measurements: adapter pairs 2; client engines 2, server engines 1; pairs of different engines 1.

<!-- /generated -->

**The two do not work together.** The three direct passes are about a missing device, another network and no broker: there is no answer in any of them. What passes through the relay shows that each understands the messages of the other, and is no direct interoperability. The results have `"through": "relay"` in the roles of such a case, `functionality/mqtt.json` has the relay in the name of the pair, and the results of a release count them apart.

| Implementation | Independence | Transport here |
|---|---|---|
| beckhoff-dotnet, version 8 | A reference | TCP, Secure ADS |
| beckhoff-dotnet-mqtt, version 7 | The same engine family: it adds a transport and a version, which is compatibility evidence, and no independent verification | MQTT |
| aioads | A reference of its own | TCP, MQTT |

What was found:

- **`answers-on-ams`**: the packages of Beckhoff answer on `<network>/<NetID>/ams` and publish the document of a device without the retain flag. aioads listens for answers on `<network>/<NetID>/ams/res` only, and sends nothing to a device whose document it has not seen. So neither knows of the other. `make mqtt` shows that first. Then it puts a program between the two, [in the script](../scripts/selftest.py), that repeats the documents with the flag and the answers on `ams/res`, and changes no message. An implementation that is to work with both has to answer where each of them listens.
- **`no-reconnect`**: a server of these packages does not come back after the broker was restarted, in two minutes. It has to be started again, and has its place again then.
- **`first-sample-before-the-handle`**: the server sends the first sample of a subscription before the answer that has the handle, and the client drops a sample for a handle it does not know. A subscription on change then has no first sample, and a cyclic one works. It is a race: now and then the client is fast enough and gets the sample. So `make mqtt` runs these two cases 5 times. It takes the right answer, exactly this loss, and exactly the next difference, records how often each came, and fails with any other answer.
- **`first-sample-twice`**: now and then the server sends the first sample of a subscription twice, both with the same value and before the answer that has the handle. Each has a time stamp of its own. A recording of all messages at the broker had it in 2 of 155 subscriptions. A client that is fast enough to keep both takes the second for a change. So `notify` then has the old value twice. That was **observed**.
- **`first-sample-twice-inferred`**: the same for `subscribe`, which would have the old value twice before the first change. That is **inferred** from the messages of the server and the code of the client, and no run had it yet. The results count it under this name. It gets the name without `-inferred` once a run has it.
- **`upload-info-of-24-bytes`**: aioads asks for 24 bytes of index group 0xF00F, and the server refuses a length that is not its own, with 1797. So aioads has no list of symbols and no types from this server, and no structures, arrays and enumerations.
- **`subscribes-to-an-address`**: aioads subscribes to the address of a symbol. The server takes subscriptions to a handle only, and refuses with 1793.
- **`device-name-of-20-bytes`**: aioads reads 20 bytes for the name of a device, and [there are 16](https://infosys.beckhoff.com/content/1033/tcadscommon/12440288395.html). It fails with a right answer.
- **`device-state-0-only`**: aioads knows the device state 0 and fails with another one.
- With TLS and with a login at the broker, nothing was tested. No TwinCAT runtime was tested.

## Programs at a local router

`make smoke` runs the programs of three adapters at the router of beckhoff-dotnet, in the same network and with the same volume. Each reads the state, writes a value, reads it back and subscribes to it: once with the device that belongs to the router, and once with one that registered as they did.

| Client | TCP | Unix socket |
|---|---|---|
| beckhoff-dotnet | passes | passes |
| ads-client | passes | the library has none |
| ads-rs | passes, except the subscription | the library has none |

- ads-rs drops the notifications for the reason it has without a router: `dotnet-server-notification-length`.
- So two implementations agree with Beckhoff's .NET router on the messages of a registration, over TCP. The socket was only used by the .NET packages themselves, which is no independent evidence.
- It is the router of the package TcpRouter, and no TwinCAT router was tested.

## Notification times

An AddDeviceNotification request has a maximum delay and a cycle time. Beckhoff's documents disagree on their unit: [the page of the request](https://infosys.beckhoff.com/content/1033/tcadscommon/12440296075.html) says 1 ms, the header of AdsLib 100 ns. `make wire` asks every client for a cycle of 100 ms and records what it sends ([wire.json](functionality/wire.json)):

| Client | Cycle time in the request | Samples from the .NET server |
|---|---|---|
| beckhoff-dotnet, adslib, pyads, ads-client | 1000000 | 109 ms apart |
| ads-rs, ads-async | 100 | 10 ms apart |
| plc4x | 100 | Refused |

plc4x subscribes to a name only after it loaded the symbols, which fails here (`plc4x-needs-online-change-count`). So it was recorded with an address in its own form, `16416/3:INT`. The .NET server refuses a notification for that index group. The servers of ads-rs and pyads accept it and send no samples, so the request is confirmed and its effect is not.

So the .NET server takes the number for units of 100 ns, as four clients do. The adapters pass on what the documentation of each library asks for, and correct nothing. **How TwinCAT reads the number is an open question here**: a server of Beckhoff's packages is not a TwinCAT runtime.

## Values that arrive wrong

These need no unusual input, and the caller sees no error:

- **AdsLib** writes a value as text when its type is not in a list: `SymbolAccess::Write` in [SymbolAccess.cpp](https://github.com/Beckhoff/ADS/blob/86429369ae9ab01c51ab12c551fb72a7a7caa398/AdsLib/SymbolAccess.cpp) has no case for SINT and LINT. It writes the characters of the number, cut or filled to the size of the variable, logs a warning and returns success. A SINT that is set to 127 becomes 49 (0x31). A program that calls the library, the unmodified `adstool` and the adapter send the same bytes, so the cause is in the library. A WSTRING gets one byte for each character, and a STRING that is too long loses its null. `AdsVariable<T>` is not affected. No case here shows it: the function needs index group 0xF00C, which no server here has. Reported as [Beckhoff/ADS#316](https://github.com/Beckhoff/ADS/issues/316).
- **ads-client** counts the size of an element once for each dimension of an array, so `writeValue` sends 24 bytes for an `ARRAY [0..1,0..2] OF INT`, which has 12. It writes to the index group and offset of the symbol, not to a handle. The .NET server refuses the write. A server that takes a write over several variables overwrites what is behind the array. Reported as [jisotalo/ads-client#203](https://github.com/jisotalo/ads-client/issues/203).
- **plc4x** drops blanks at the end of a string.
- **pyads** sends a STRING as UTF-8 and a WSTRING without its null.

## Known differences

[tests/known-differences.tsv](../tests/known-differences.tsv) lists them with the exact answer that is expected and where the cause is. They never count as passes, and one that no longer reproduces fails the run. The only exception is a difference that is a race between two messages: a run may see it or not, and says how often it did. Most are defects or limits of one library; for the first group it is not known here which side TwinCAT agrees with.

Those of Secure ADS are in [tests/secure-differences.tsv](../tests/secure-differences.tsv), in the same way.

Differences between two readings of the protocol:

- **`dotnet-server-notification-length`**: in a notification, the .NET server's stream length is 4 less than the bytes that follow it: 22 for one sample of 2 bytes, where 26 bytes follow. It leaves out the stamp count. ads-rs and AdsLib compare the length with the frame and drop the notification, ads-rs without a word and AdsLib with a line in its log. Its release v113.0.33 did not compare it. The other clients do not mind.
- **`ads-async-refusal-layout`**, **`pyads-refusal-layout`**: ads-rs and AdsLib read a refused route as a status tag of 4 bytes, and that is what the server here sends. ads-async and pyads know other bytes for a wrong password, which a recording of PLC4X has too: `0100 0004 07000000`, a tag that claims 1024 bytes. AdsLib and ads-rs would not read those as a refusal.
- **`ads-client-asks-for-any-length`**: ads-client asks for 0xFFFFFFFF bytes when it does not know the length. The .NET server answers 1797 (0x705).
- **`plc4x-short-upload-info`**: plc4x reads 24 of the 64 bytes of 0xF00F. The .NET server answers 1797.
- **`ads-rs-names-without-null`**: the .NET client and ads-client end each name in a sum command with a null, which the server of ads-rs does not expect. It answers 1808 (0x710).
- **`ads-rs-release-by-offset`**: the server of ads-rs looks for the handle to release in the index offset. Beckhoff documents it in the data, where its own client puts it.

What a server does not have:

- **`adslib-old-upload-info`**: AdsLib asks for the size of the symbol list with index group 0xF00C. The .NET server answers 1793 and has 0xF00F only, which the other clients use; ads-async has neither.
- **`dotnet-client-needs-symbol-list`**: before the .NET client gets a handle by name, it asks for the size of the symbol list (0xF00F). The server of ads-async has no symbol list and answers 1796 (0x704), so the client reads and writes nothing by name.
- **`ads-async-no-type-table`**: ads-client needs the description of a type, which ads-async does not have.
- **`plc4x-needs-online-change-count`**: plc4x subscribes to `TwinCAT_SystemInfoVarList._AppInfo.OnlineChangeCnt` and to 0xF008 when it connects, and does not connect without them.
- **`pyads-types-by-sum-command`**: pyads asks for the type of a symbol with a sum command, which the .NET server does not have.
- **`ads-async-no-sum-read-ex`**, **`ads-rs-only-sum-read-ex`**: one has 0xF080 only, the other 0xF083 only.
- **`dotnet-sum-notify-by-handle`**: the package subscribes in a sum command to handles only.

Defects and limits of a server:

- **`ads-async-one-error-for-all`**: when an item of a sum read fails, ads-async answers the whole command with that error. The clients expect an error for each item.
- **`ads-async-server-64-bit-write`**: a write of an integer of 8 bytes, or of a structure, gets 1792 (0x700) on Linux.
- **`pyads-server-no-ads-errors`**: the server does not answer a request for something it does not have, so the client waits.
- **`pyads-server-case-of-names`**: aioads sends the name of a symbol in capitals, which is right for TwinCAT. The server compares the case, does not find it, and does not answer. So aioads reads and writes nothing by name there.
- **`ads-async-server-writes-by-handle`**: the server takes a write to a handle or to a name only, and refuses one to an address with 1792 (0x700). aioads writes to addresses.
- **`ads-async-server-no-types`**: the server has no type table, 1796 (0x704), and aioads needs it for enumerations, structures and arrays.
- **`ads-async-server-wstring-as-byte`**: the server gives a `WSTRING` the type ID 17, a byte. aioads goes by the ID and not by the name, so it gives the first byte.
- **`pyads-server-state-is-fixed`**: WriteControl succeeds and changes nothing.
- **`pyads-server-symbol-strings`**: the entry of a symbol has a blank between its strings, and not a null.

Defects and limits of a client:

- **`ads-async-64-bit-as-4-bytes`**: the client takes integers of 8 bytes for 4 bytes on Linux.
- **`ads-async-few-types`**, **`ads-async-no-wstring`**, **`pyads-few-types`**, **`adslib-few-types`**, **`ads-client-no-64-bit-dates`**, **`pyads-no-structures-from-the-device`**: the library does not convert these types.
- **`ads-async-flat-arrays`**, **`pyads-flat-arrays`**: an array with two dimensions comes as one list.
- **`ads-async-file-names`**: the client cannot send the name of a file.
- **`ads-rs-empty-list`**: a list of a directory that does not exist is empty, and no error: the client takes 1804 (0x70C) for the end of the list.
- **`ads-client-multi-array-size`**, **`pyads-string-is-utf-8`**, **`pyads-wstring-without-terminator`**: see [above](#values-that-arrive-wrong).
- **`plc4x-no-error-number`**: when one item of a sum command fails, the driver gives no ADS error for any of them.

Seen as well, with a client that is not an adapter: the .NET server keeps the notifications of a client whose connection closed, and sends them to the next connection from the same AMS address. A consumer should delete its notifications, and ignore handles it does not know.

## OT Fabric's own stack

`ghcr.io/otfabric/ads-interop-otfabric` is go-ads behind the same contract ([own/go-ads/README.md](../own/go-ads/README.md)). It is no reference and never one of the independent implementations, and nothing on this page counts it. What a result with it is worth depends on the pair, and on the protocol engine that each side declares in `versions.yaml`, not on the name of an adapter:

- **The engine of go-ads on every side** is internal evidence: the engine agrees with itself. The result says `"evidenceClass": "internal"`, and in the terms of the [functionality matrix](FUNCTIONALITY.md) it is at most the letter O. Anything that wraps go-ads is the same engine.
- **go-ads with another engine** is independent verification of go-ads. The result says `"evidenceClass": "independent"`. It is evidence about go-ads and no second opinion about the reference.
- **adsctl with go-ads** is the full stack end to end, and internal, because adsctl wraps go-ads. It is not run here; adsctl has those tests.
- **Recorded device traffic** is a category of its own, apart from both: it says what a device sent, not whether two live implementations agree. No result here has it.
- No table above has any of these results, and no number. They are in `reports/gate/` of a run of `own/go-ads/Makefile`, they say `"gate": "otfabric"`, and `scripts/functionality.py record` refuses them. They are published in the summary and the artefacts of the workflow **Own stack (go-ads)**, the two classes apart, and go-ads records its claims from there in its own repository.
- Its known differences are apart from the tables of `tests/`, in `own/go-ads/`, with the same columns. Where a reference does with it what it does with another server, the line has the id of this page.
