# Requirements

| ID | Requirement |
|---|---|
| R1 | Nothing here knows a library under test: no import, build step, expectation or name of a consumer in adapters, fixtures, schemas, scripts or tests. Documentation may name consumers. The one exception is `own/` with its workflow and its entry `own_implementations` in `versions.yaml`: OT Fabric's own stack behind the contract, which is no reference, is in no release, and whose results are never recorded as evidence ([own/go-ads/README.md](own/go-ads/README.md)) |
| R2 | A reference is an independent implementation. A wrapper around another reference is not counted as a second one, and OT Fabric's own stack is never counted as one, whichever side of a pair it is on |
| R3 | Every adapter follows one container contract: the same commands, documents and exit codes |
| R4 | Nothing floats: upstreams are pinned by commit or exact version, base images by digest, and `versions.yaml` mirrors the pins |
| R5 | An operation an adapter cannot do is reported as unsupported, never as a success. Skips and known differences are never counted as passes |
| R6 | Only images whose licences allow redistribution are published, with their notices |
| R7 | Every client gets an IP address of its own: several upstream projects report that TwinCAT accepts one TCP connection per client address |
