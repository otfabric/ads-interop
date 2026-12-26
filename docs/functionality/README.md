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
| `wire` | `own`: its own protocol stack. Otherwise the name of the implementation whose stack it uses for the client |
| `status` | `supported`: the library provides it. `partial`: a subset, which `note` describes. `raw`: no function for it, and the public low-level function in `api` can carry it. `unsupported`: confirmed absent. `unverified`: not established. `not-applicable`: the role does not exist, or the feature has no meaning for it |
| `access` | `high`: a function for it. `low`: only by sending the bytes through a public low-level function; the caller makes the protocol data. Then `status` is `raw`, unless the feature is that low-level command itself |
| `api`, `evidence` | The function, and `file:line` in the pinned source. Needed for `supported`, `partial` and `raw` |
| `aspects` | For the features of a category with `aspects`. `describe`: gives the description of the type. `read`: gets the bytes. `decode`, `encode`: converts them. `write`: writes a value of the type |
| `deviation` | The feature is there, and what it does differs from the documentation or the other implementations: a server that lets the client wait instead of answering an ADS error, for example. That is not `unsupported` |
| `verification`, `testEvidence` | For an implementation without an adapter here: who its own repository tested it with (`independent`, `own`, `none`), and where |
| `adapterCode` | `true` when the adapter here makes the cases of the feature pass, not the library |

`raw` needs something in the library for the feature: a constant, a structure or an example. Without it the feature is `unsupported`, although a request with other numbers could carry its bytes too.

Example, the sum commands of AdsLib: native implementation absent, low-level `ReadWrite` available, so `raw`. The adapter packs nothing itself and reports the operation as unsupported.

What an adapter offers and what was tested is not in these files: `../../tests/features.tsv` ties the cases to the features, and `results.json` has the recorded outcomes. `wire.json` lists the features whose requests were recorded.
