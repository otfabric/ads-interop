# Requirements

| ID | Requirement |
|---|---|
| R1 | Nothing here knows a library under test: no import, build step, expectation or name of a consumer in adapters, fixtures, schemas, scripts or tests. Documentation may name consumers. The one later exception is `own/`, for OT Fabric's own stack |
| R2 | A reference is an independent implementation. A wrapper around another reference is not counted as a second one |
| R3 | Every adapter follows one container contract: the same commands, documents and exit codes |
| R4 | Nothing floats: upstreams are pinned by commit or exact version, base images by digest, and `versions.yaml` mirrors the pins |
| R5 | An operation an adapter cannot do is reported as unsupported, never as a success. Skips and known differences are never counted as passes |
| R6 | Only images whose licences allow redistribution are published, with their notices |
| R7 | Every client gets an IP address of its own: several upstream projects report that TwinCAT accepts one TCP connection per client address |
