# Data of the functionality matrix

`features.json` lists what ADS has. `implementations/<name>.json` says what one implementation supports natively, from its source at the pinned version:

```json
{
  "schemaVersion": "1.0",
  "implementation": "example",
  "version": "1.2.3",
  "revision": "<commit, or null>",
  "language": "Rust",
  "wire": "own",
  "features": {
    "command.read": {
      "client": {"status": "supported", "access": "high", "api": "Device::read", "evidence": "src/client.rs:120"},
      "server": {"status": "not-applicable"}
    },
    "type.struct": {
      "client": {"status": "partial", "access": "high", "api": "...", "evidence": "...", "note": "...",
                 "aspects": {"describe": "supported", "read": "supported", "decode": "unsupported", "encode": "unsupported", "write": "unsupported"}},
      "server": {"status": "not-applicable"}
    }
  }
}
```

| Field | Values |
|---|---|
| `wire` | `own`: its own protocol engine. Otherwise the name of the implementation whose engine it uses for the client. For an adapter, `versions.yaml` declares the engine of each role, and `make check` holds the two against each other |
| `status` | `supported`: the library provides it. `partial`: a subset, which `note` describes. `raw`: no function for it, and the public low-level function in `api` can carry it. `unsupported`: confirmed absent. `unverified`: not established. `not-applicable`: the role does not exist, or the feature has no meaning for it |
| `access` | `high`: a function for it. `low`: only by sending the bytes through a public low-level function; the caller makes the protocol data. Then `status` is `raw`, unless the feature is that low-level command itself |
| `api`, `evidence` | The function, and `file:line` in the pinned source. Needed for `supported`, `partial` and `raw` |
| `aspects` | The parts of a feature, each with a `status` of its own. For the clients of a category with `aspects`, `describe`: gives the description of the type. `read`: gets the bytes. `decode`, `encode`: converts them. `write`: writes a value of the type. A feature can also have `aspects` of its own for a role, in `features.json` |
| `deviation` | The feature is there, and what it does differs from the documentation or the other implementations: a server that lets the client wait instead of answering an ADS error, for example. That is not `unsupported` |
| `verification`, `testEvidence` | For an implementation without an adapter here: how far its own repository tested it, and where. With another implementation: `behaviour`, `partial`, `deviations` or `exchange`, see [Levels](#levels). With itself: `own`. Not at all: `none` |
| `gap` | For an implementation with a protocol stack of its own and no adapter here: what is missing of a feature that is not whole, as `why`, and what it would take, as `kind`. `implementable`: documented, or shown by another implementation. `evidence`: known by name or number only. `on-purpose`: a decision |
| `reference` | `true` for a reference without cases in the matrix, which only `make mqtt` runs. No implementation has it now. Its features count for the [union](#the-union), and its page shows no test |
| `adapterCode` | `true` when the adapter here makes the cases of the feature pass, not the library |

`raw` needs something in the library for the feature: a constant, a structure or an example. Without it the feature is `unsupported`, although a request with other numbers could carry its bytes too.

Example, the sum commands of AdsLib: native implementation absent, low-level `ReadWrite` available, so `raw`. The adapter packs nothing itself and reports the operation as unsupported.

What an adapter offers and what was tested is not in these files: `../../tests/features.tsv` ties the cases to the features, and `results.json` has the recorded outcomes, see [Outcomes](#outcomes). `wire.json` lists the features whose requests were recorded.

## The union

`FUNCTIONALITY.md` compares each implementation without an adapter with all references together: what it has to the same extent, what only it has, and what it lacks, with the references that have it. The lists come from `status`, so a corrected cell corrects them too.

Where a feature has `aspects`, each of them is compared on its own, and the union has the best that any reference has of each. So a reference that describes properties and another that reads them give a union with both, and who only describes them has a part of it. `make functionality-check` wants `aspects` for a feature that is `partial` for a reference and for the implementation, when no reference has all of it: two parts could be different ones. It also refuses `not-applicable` for what a reference has in the same role.

A feature that no reference has can still be here, with the project it is known from in `mechanism`.

## Outcomes

`results.json` has one outcome for each case and each pair of a client and a server; [COMPATIBILITY.md](../COMPATIBILITY.md#results) has how many. `make check` and `make record` fail when one is missing, there twice, or not of this matrix. The expected ones come from the lists of cases and the roles of the adapters, so an outcome that disappears is noticed whatever it was.

| Outcome | Meaning |
|---|---|
| `pass` | It ran, with the expected result |
| `known-difference` | It ran, with exactly the result that `tests/known-differences.tsv` lists |
| `unsupported` | It did not run: the client or the server does not declare the operation |
| `dependency` | It did not run: the case before it wrote nothing, so there is nothing to read back |
| `not-tested` | It did not run: the server does not have the fixture |

`mqtt.json` is the same for `make mqtt`. A pair with a relay between its sides has it in the middle, as in `aioads > relay > beckhoff-dotnet-mqtt`, and is no direct interoperability.

In the results of a run, `dependency` and `not-tested` are both `not-tested`, with the reason.

## What is counted

| Measurement | Counting rule |
|---|---|
| Interoperability test results | Every executed adapter pairing |
| Independent protocol engines | Each distinct engine once per role |
| Independent verification | Pairings between genuinely different protocol engines |

The engine of each side of a pair is what `versions.yaml` declares for that role. `engines.json` is derived from it and from the recorded outcomes at every `make functionality`: the engine of the client and of the server of each recorded pair, `"sameEngine": true` where they are one, and the three numbers. `results.json` and `mqtt.json` are records of runs and are not rewritten for it; every outcome in them stays.

A pair with the same engine on both sides shows that the engine agrees with itself. Two adapters with one engine on the same side, as pyads and adslib as clients, are one witness: the pages show both, joined by `=`, and count one pair of engines. Wrappers, language bindings and versions of a library that share an engine are all run, and every one of their results is kept: they are valuable compatibility evidence, because a binding or a version can fail where the engine does not. They count once where independent verification is counted.

## Levels

How far implementations with another protocol engine confirm a feature in a role. A case counts as passed when it passes with at least one of them.

| Level | Letter | Condition |
|---|---|---|
| `behaviour` | C | Every case of the feature passes, one of them shows an effect or a value, and the library has the feature whole |
| `partial` | P | What ran passes, and a case did not run, or the library has a subset |
| `deviations` | K | A case passes, and another never does, or the page of the library names a deviation |
| `exchange` | R | Only cases pass whose success shows an answer: `{}`, `any`, an ADS error, or a line in `tests/exchange-only.tsv` |

So WriteControl of the pyads server, which answers with a success and keeps its state, is `deviations` and not `behaviour`. The level says nothing about cases that nobody wrote.
