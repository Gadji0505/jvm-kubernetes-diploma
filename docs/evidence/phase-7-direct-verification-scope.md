# Direct optimizer verification scope

Date: 2026-10-21. This checkpoint adds concrete static/random/PSO/BFO/hybrid selectors and shared Proposal mode isolation. It does not add direct CLI configuration, a new Linux image, or direct JVM benchmark results.

- `phase-7-direct-unit-final.txt`:168tests PASS6.975s, including14direct tests. Explicit analytic feedback, deterministic replay, real child os._exit(23), closed-file failure, strict headers, global projection, exact physical budget, independent batch-driver agreement.
- `phase-7-direct-types-final.txt`: strict Pyright0 errors/0warnings/0infos. Initial3annotation errors are retained in `phase-7-direct-types.txt`.
- `phase-7-direct-controller-http.txt`: initial8directHTTP tests PASS123.151s, preceding final small-context guard.
- `phase-7-direct-http-full.txt`:130tests/1failure340.630s. All8directHTTP tests pass. Existing frozen-search remeasurement test fails because trial2 is explicitly failed with TelemetryError instead of becoming a third observation.
- `phase-7-direct-http-failure/manifest.json`: original6files178246bytes with hashes, copied byte-for-byte from the preserved failing fixture. Event error is `Runtime snapshots do not bracket offered traffic and drain`; exact RuntimeWindow boundaries were absent from that error. All33HTTPrequests in trial2 succeeded (26warmup/7measure). Model has2observations/1failure, no pending; trial2 decision has no Measurement and confirms rollback. This is a synthetic transport fixture, not a JVM benchmark.
- Added diagnostic-only timestamps to that TelemetryError and error-event context to the test assertion; no condition/tolerance/SLO/retry changed.
- `phase-7-direct-frozen-diagnostic.txt`:3targeted repeats PASS26.122s. The earlier temporal mismatch cause is unresolved; passing repeats do not prove a fix.
- `phase-7-direct-http-final.txt`: full rerun after diagnostic change PASS130tests347.360s. This is current regression evidence, not proof that the initial temporal mismatch cause has been fixed.

HTTP tests operate real loopback clients/servers and event loops, journals, common controller, Lease and actuators with explicitly synthetic Kubernetes/Prometheus responses. Their measurements are only protocol fixtures. Original phase6 JVM campaign remains bound to its old pinned runtime and is not resumed with this changed source.
