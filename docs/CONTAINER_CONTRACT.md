# Container contract

Version: **0.1, a draft** (`contract_version` in [versions.yaml](../versions.yaml)). No adapter implements it yet. Version 1.0 comes with the first adapters and may differ from this text; from then on a breaking change bumps the major version and an addition the minor one.

Every adapter image will have the same commands, documents and exit codes, so that a consumer depends on this document and not on an adapter.

## Commands

```text
ads-interop server [flags]
ads-interop client <operation> --host HOST [flags]
ads-interop print-capabilities
ads-interop print-fixture [NAME]
ads-interop version
```

- `server` serves the ADS device a fixture describes, until SIGTERM or SIGINT.
- `client` runs one operation and prints one result. The operations are defined with version 1.0.
- `print-capabilities` says which roles and operations the adapter has, and which upstream version it wraps.

## Output

- stdout carries JSON only, except for `print-fixture` and `version`. Every document has a `schemaVersion`.
- stderr carries diagnostics for people and is not part of the contract.
- Every wait is bounded by a timeout flag.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | The operation failed |
| 2 | Usage error; nothing was sent |
| 3 | The adapter does not support the operation |
| 4 | Timeout |
| 5 | Protocol error |
| 6 | Connection error |
