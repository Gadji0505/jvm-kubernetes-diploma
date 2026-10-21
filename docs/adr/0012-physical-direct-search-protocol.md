# ADR0012: direct strategies use the same physical trial protocol

Status: accepted; numerical batches, structural protocol, durable DirectOptimizer and strict schema2/shared CLI implemented. Previous full130HTTP rerun passed; schema2 step173unit/11targeted CLI HTTP/strict0. Original temporal-bracket failure retained, root cause unresolved. New-image direct cluster trials and comparative research pending; configuration details in ADR0013.

Date:2026-10-21. Foundation checkpoint:c227d0a; subsequent numerical change is recorded separately.

## Problem

`run_direct` calls a synchronous evaluator. It is useful for numerical verification but does not provide asynchronous cluster execution, per-row write-ahead proposals, recovery, or immutable strategy binding. A comparative claim requires physical static/random/directPSO/BFO/hybrid trials under the existing controller safety protocol. Replacing physical evaluations with GP predictions would invalidate that comparison.

## Decisions

1. Factor numerical search into `search_batches`: offer candidate rows, suspend, validate actual projected coordinates and feedback, then update population. `maximize` drives this same process synchronously for cheap acquisition evaluations. Preserve previous RNG sequence/formulas/budget behavior; use pre-change analytic traces as regression evidence. This part is implemented. A generator is memory state, not a journal.

2. Introduce a structural optimizer protocol consumed by TrialLedger/OnlineController. It includes space/SLO/objective policy, pending proposal, observations/failures, ask/tell/fail/epoch preview and a binding descriptor. OnlineOptimizer remains BO. A separate direct implementation owns direct history and deterministic population replay. No dummy GP is fitted or reported for direct methods.

3. Preserve schema1 BO configuration canonicalization and the exact old BO model header. New strategy documents need a separate strict schema/envelope; adding default fields to RunConfiguration would change old canonical snapshots. A planned schema2 envelope contains an existing schema1 execution configuration plus explicit strategy options. JSON cannot name executable classes/imports. Existing evidence must remain readable; changed engine source still requires a new runtime image/session.

4. Bind strategy kind, seed, physical budget, search parameters and feedback policy before the first trial. A BO model journal must reject direct proposals; a direct journal must reject BO headers. Shared Proposal parsing may add explicit direct modes, with each journal enforcing its own mode set. Existing TrialLedger schema4 can retain its physical semantics if the binding and proposal contract remain explicit; do not silently reinterpret old records.

5. Each baseline, attempted candidate and remeasurement consumes one physical trial. Calibration is included in the declared total. A failed attempt remains a failure record and consumes its budget; no replacement numeric Measurement is written. Duplicate projected configurations are new physical trials, never cached scores. Static holds a preregistered configuration; random/direct methods still use the same validation and rollback rules.

6. Direct proposals persist per-row inputs needed for replay, including context/epoch, actual active region, candidate and ordering. Reopening reconstructs the deterministic search from seed and completed feedback, without replaying HTTP or mutations. If a batch was only partially completed, remaining rows resume after reconciliation of the one pending physical trial. A callback/evaluator exception cannot cause the batch to be treated as already measured.

7. Store particle coordinates in the global normalized SearchSpace. A current ChangeLimits region is a projection constraint, not a new coordinate system for remembered particle/personal-best positions. Map a proposed global point into the aligned local bounds, repair coupling through SearchSpace, and return global encoded actual coordinates. A new region after acceptance applies to each next physical proposal. Document boundary projection and duplicate behavior in the comparison protocol.

8. Internal direct-search feedback is an explicitly bounded feasibility rank, not reported JVM objective. A candidate valid and feasible can receive `1/(1+J)`; a valid infeasible candidate with violation sum `v>0` can receive `-v/(1+v)`; invalid data/execution failure receives the lowest internal rank `-1`. Thus feasible outranks infeasible, which outranks unavailable data, without inventing a latency, OOM count or measured objective. The exact policy must be typed, versioned and tested before use; the current `run_direct` policy is not yet changed by this decision.

9. Context epochs and forced calibration need explicit shared rules. BO residual drift and direct context handling must be described as algorithm differences or controlled by an ablation. Never mix measurements from different declared contexts into one population feedback batch without a defined reset policy. Historical records remain available even if a context change resets the active search population.

10. Acceptance, actuator intents, Lease, Service route proof, freshness, exact memory events, rollback and failure budgets remain in the shared controller. The direct implementation selects candidates; it does not implement a weaker independent mutation loop. A new Linux image and real Job must exercise every exposed strategy before comparison results are claimed.

## Required verification before this ADR is fully implemented

- Numeric search: old traces preserved; budget truncation, projection/feedback validation, caller memory ownership and asynchronous pauses tested.
- Direct replay: partial batch, pending proposal, journal/model resolution gaps, interrupted trial, header mismatch and budget extension rejection.
- Controller integration: same HTTP/Kubernetes/Prometheus protocol fixtures, exact no-fabricated-measurement handling, safe rollback and context/failure reset behavior.
- Real cluster: baseline and candidate measurements for each strategy, actual acceptance/rollback, exported raw audit and immutable image/session identity.
- Research: pilot pressure/variance, preregistered equal physical/wall-time accounting, all failures retained, multiple seeds/contexts/ablations and independent validation. VPA has its own control cadence; report its wall-time resource/SLO behavior rather than pretending recommendations are identical physical trial units.

## Consequences

The durable adapter is more work than running `run_direct` in a worker thread. It avoids holding an unjournaled numerical stack across physical mutations and avoids synchronous callbacks that block the event loop. Deterministic replay costs additional cheap computation on resume; it must not consume extra physical measurements. Existing online-6-5a evidence is frozen under its original image, while implementation continues in new sessions. No algorithm superiority follows from this architectural decision or the functional safety campaign.
