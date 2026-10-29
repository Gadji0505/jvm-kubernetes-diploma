# CPU2M: bounded pressure-knee calibration

Дата2026-10-29. Exploratory calibration, не сравнение оптимизаторов. CPU1M/25–400RPS дал0.79668cores при400RPS против общей quota2cores. Новый план усиливает CPU iterations до source maximum2000000 и проверяет заранее выбранные200/400/800RPS. Никакая ступень заранее не объявляется успешной или неуспешной.

## Условия до Job

Те же independent initial Xms128/Xmx512MiB, CPU500/1000m, memory512/1024MiB на каждый из двух Pod. Сохраняется warmed cohort; это не cold-start/paired comparison. ProfileCPU, cpuIterations2000000, allocationKib0/blockKib64/retainKib0. До запуска: owned actual JVM/JAR/kernel preflight, restart0,3Ready nodes, VPAOff/terminal writers, free space; две отдельно записанные API-proxy parameter probes должны подтвердить принятие2M и allocation0. Их latency не входит в Service dataset.

Static B3, seed37, deterministic open-loop/concurrency32/timeout5s,40s warmup60s measure/cooldown5. По rate меняется контекст и выполняется baseline calibration; настроек JVM/Pod внутри серии не меняем. Максимум iterations из source properties не повышается. Pinned runner07b03/source819e сохраняется.

| Trial | RPS | Scale относительно20RPS | Planned warmup | Planned measured |
|---|---:|---:|---:|---:|
|1|200|10|8000|12000|
|2|400|20|16000|24000|
|3|800|40|32000|48000|

Планируемые суммы при полном завершении:56000warmup+84000measured arrivals. Они не выдаются за successes. Длительность и объём каждого окна ограничены существующим traffic runner; общий physical attempt budget3 неизменен.

## Правила исходов, фиксируемые до результатов

SLO/quality не ослабляются: p95<=200ms, error<=1%, completion>=0.99, coverage>=0.95, min_started100/min_duration30s/max_staleness30s, exact OOM/restart safety и более строгая telemetry freshness selection15s.

Классификация calibration делается независимо от самого production assess:

- accepted: пригодное Measurement проходит SLO, нет safety revocation;
- slo_rejected: данные пригодны, но latency/error/completion/restart/OOM constraint нарушен; это всё ещё observation, а не отсутствующее измерение;
- invalid_data: Measurement есть, но duration/started/coverage/freshness недостаточны; исходное model failure сохраняется;
- unmeasured_failure: Measurement отсутствует, есть явная recorded failure reason; не вычислять/подставлять J;
- revoked: safety veto отменяет принятие, даже если исходные данные/SLO формально проходили.

Число model observations, model failed_trials, непринятых calibrations и статус Job — разные величины. Нельзя назвать весь run успешным только потому, что failed_trials0. Missing metric не равна0; отсутствие GC percentile при доступных zero-event counters обозначается отдельно.

При первой непринятой baseline controller останавливает exploration. После terminal сохраняется фактический attempt prefix и все raw/decision/error события. Не добавлять несуществующие результаты доB3, не пропускать rejected rate, не возобновлять оставшийся schedule слепо и не увеличивать quota/SLO ради PASS. Baseline route не меняет ресурсы: остановка traffic и подтверждение прежней конфигурации не выдаются за ресурсный rollback.

## Аудит полного или остановленного prefix

После terminal: сохранить Job/Pod/logs и exactUID, streaming export исходных bytes, generic hash-chain/model/ledger/raw/quantile/kernel/route проверки с ACTUALattemptcount. Затем проверить policy/plan seal, CLI schedule и фактические contexts как prefix200/400/800, constant actual resources/JVM cohort, workload headersCPU2M и accepted-prefix/first-rejection stop rule.

Для имеющегося Measurement независимо пересчитать Prometheus reductions и SLO/quality labels. Для absent/partial Measurement сохранить доступные raw rows и явно отметить неполноту/причину; не подменять их завершённым окном. При неожиданном infrastructure/revocation/hash/replay нарушении остановить интерпретацию и разобрать реальную причину, не ослаблять старый successful-sweep verifier.

Если все3calibrations приняты, это только факт наблюдаемого диапазона, не доказательство отсутствия saturation при любом rate. Если поздняя calibration rejected, её raw error/drop/latency/throttle показываются вместе с successful prefix. Независимые repeats/CI отсутствуют; ascending rate/time/JIT/carry-over confounding остаётся.

## Доказательства и ресурсы

Plan/config/sealZIP фиксируются до Job creation. Sessioncpu2-pilot-7-1 и отдельный Job не переиспользуют журналыCPU1M. Во время измерений не выполнять host builds/tests/новые эксперименты; только read-only observation и лёгкое ведение документации. Все результаты сохраняются, включая неудачные.

Оценка request-only порядка42MiB для140000planned arrivals при~295bytes/arrival — не измеренный CPU2M dataset. Проверить actual free space до запуска, после run — реальный bytes/arrival. Большие B97/repeats требуют отдельного verified archive/retention/capacity решения; этотB3 не снимает указанного gate. Следующие allocation/GC/warmup/fixed-rate repeats и confirmatory freeze остаются обязательными.
