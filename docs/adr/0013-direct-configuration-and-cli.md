# ADR0013: explicit direct configuration envelope and shared CLI

Status: implemented and verified:173unit/11targeted CLI HTTP/strict types pass. New-image cluster trials pending.

Date: 2026-10-21. Builds on ADR0012 and checkpoint38463c7.

## Problem

The concrete DirectOptimizer could execute through OnlineController but production CLI always constructed OnlineOptimizer. Adding optional direct defaults to RunConfiguration would change the canonical bytes of every existing schema1 policy and invalidate saved campaigns.

## Decision

1. Preserve RunConfiguration schema1 fields/defaults exactly. Capture its existing example canonical SHA-256 before editing: `a153732ca7be1cbcc65507cee5d08a55114e8e1433266a2bde8d01d44fbcf78b`. A regression test checks this fixed value.
2. Add schema2 DirectRunConfiguration with exactly schema/execution/strategy. Execution is a fully validated schema1 RunConfiguration; strategy is a closed DirectOptions dataclass. Parsing remains bounded to1MiB, rejects duplicate/unknown fields, wrong scalar types, nonfinite values and unsupported enums. JSON cannot request imports or executable classes.
3. The full envelope is normalized, saved and hashed. execution_configuration provides API/traffic/controller settings; make_optimizer constructs either concrete BO or concrete direct. Inner online/gp fields are retained and validated for composition compatibility but do not configure the direct algorithm, appear in its algorithm binding, or create a GP. Changing any saved envelope field still prevents resume.
4. DirectOptions.total_trials is the immutable physical campaign budget B. It affects population schedules and cannot be extended on resume. CLI --trials/--scales selects a partial total S<=B, not an additional number of attempts. New direct without either uses S=B. Resume without an override retains the last non-recover schedule, even if partial; recover offers no new traffic. Baselines, repeats and failed/interrupted attempts all count.
5. Explicit overbudget schedules fail before creating state or contacting APIs. BO schema1 keeps its previous extendable invocation schedule semantics and default total10. Both strategies share signals, Lease, actuator recovery, safety/failure budget and raw measurement handling.
6. Job rendering derives namespace/traffic checks from inner execution but mounts the full immutable envelope. An invalid budget is rejected before rendering. This does not make the old Linux image capable of schema2: new source requires a new image and session.
7. Read-only session audit uses the same concrete factory, independently recalculates raw metrics/objective/kernel counters and checks no predictions/GP binding for direct. Direct audit requires explicit --runtime-evidence pointing to a pinned runner check; it cannot trust its own journal as the expected runtime. Legacy BO retains the existing phase6 evidence default. Crash-gap audit accepts completed observations plus explicit failures before the pending attempt.

## Evidence and limits

Five new unit tests cover the old canonical hash, all concrete factories/reopening, strict nested schema, budget limits and full-envelope Job rendering. The complete unit set is173PASS6.540s, strict Pyright0 after correcting two over-specific type-check annotations; initial diagnostic output is retained. Eight new real-child CLI tests pass: all5methods check/new/partial-resume/full-resume/recover, default B, immutable seed, overbudget refusal and physical child kill with no-traffic recovery. Final combined old BO/new direct CLI rerun:11tests PASS117.620s. The previous checkpoint's full130HTTP regression was not repeated because shared actuation/telemetry/search logic did not change; this step targets parser/factory/CLI/rendering and preserves prior coverage without claiming a new full138test run.

The new auditor also passes the original real phase6 nine-attempt export (5observations/4failures) without changing any source export file. Direct auditor paths still require new actual cluster evidence; synthetic loopback routes are intentionally not accepted as real Service benchmark data. Offline check of direct-example.json proves parsing and runtime discovery, not Kubernetes connectivity or performance. No comparative algorithm claim follows from this change.
