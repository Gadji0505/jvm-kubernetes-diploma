# Allocation/GC calibration: protocol before measurements

Дата2026-10-30. Exploratory calibration, не confirmatory comparison. После CPU2M обнаружена потеря completion на800RPS; этот отдельный план исследует allocation pressure, не продолжает rejected CPU schedule.

## Замороженные условия исследования

Профиль ALLOCATION, cpuIterations0, retainKib0, blockKib64. Три последовательно исполняемых независимых по журналам staticB1 sessions с allocationKib1024/4096/16384,200RPS,40s warmup/60s measure/cooldown5, seed41, deterministic arrivals/concurrency32/timeout5s. Каждая session имеет одну baseline calibration и новые WAL; CLI scales1 относительно200RPS. Между sessions сохраняется warmed cohort, если инфраструктура не нарушена. Это не независимые статистические повторы: order/elapsed time/JIT/GC history confounding остаются.

| Очередь | Session | Allocation на запрос | Номинальная allocation intensity | Scheduled warmup / measure |
|---|---|---:|---:|---:|
|1|allocation-7-1|1MiB|200MiB/s|8000/12000|
|2|allocation-7-2|4MiB|800MiB/s|8000/12000|
|3|allocation-7-3|16MiB|3200MiB/s|8000/12000|

Номинальная intensity — requested bytes/request × offered RPS, а не измеренная скорость allocator. При dropped/rejected requests это верхняя оценка запланированного payload, не подтверждённые allocated bytes. ALLOCATION убирает только явный integer CPU loop: zeroing, touches каждого64bytes, checksum, HTTP и GC всё равно потребляют CPU. Source max-allocation65536KiB, max-block1024KiB не изменяются. volatile lastAllocation удерживает последний block, retain0 не означает отсутствие всех живых объектов. HTTP/protocol/JVM overhead отдельно не измерен. Большой payload разбивается на64KiB arrays; не называть этот профиль тестом единичных humongous allocations.

Baseline на каждый Pod Xms128/Xmx512MiB, CPU500/1000m, memory512/1024MiB;2Pod, G1, pinned image07b03/source819e. Перед первой session mandatory fresh actual API/JVM/kernel/owned UID/JAR preflight,3Ready nodes, terminal writers, VPAOff, storage headroom минимум512MiB на host и PV, отдельно recorded parameter acceptance probes для каждого размера на обоих Pod. Их latency не входит в Service dataset. После Docker restart старые UID/JVM identities не предполагаются сохранёнными: фактические новые identities записываются, runtime matching/maintenance recovery проверяются production path. Никаких произвольных annotation edits или удаления pending intent.

## Stop rules и аудит

SLO/quality без изменений: p95<=200ms, error<=0.01, completion>=0.99, coverage>=0.95, started>=100, duration>=30s, staleness<=30s; collector selection15s; kernelOOM/restarts0. Нельзя увеличивать concurrency, limits, heap или ослаблять SLO для завершения лестницы. Каждый новый config/manifest и seal SHA фиксируется до соответствующего Job; общий план фиксируется до первой session. Ни один Job не запускается дважды из-за observer timeout.

После каждого terminal: сохранить Job/Pod/logs/UID; readonly stream export; generic replay/hash/raw counts/quantiles/kernel/route audit с actual attempts; final actual API/JVM/kernel proof; independent frozen config/header/context/outcome/Prometheus arithmetic. Три allocation sessions нельзя выдавать за один непрерывный model budget или три независимых повтора.

При первом непринятом baseline или infrastructure/quality/safety нарушении прекратить всю лестницу. Остальные sessions не запускать. Сохранить явный actual prefix и failed initialization/partial raw, не вычислять J при отсутствии Measurement. Valid SLO rejected остаётся observation, invalid/missing/revoked — отдельные failures; generic Job status и failed_trials различаются. Baseline route не меняет ресурсы, traffic stop не ресурсный rollback. Missing GC counters не нули; при подтверждённых zero-event counters p99 не оценивается. Для положительных GC counts проверить histogram compatibility/pooled percentile и extrapolation caveats независимо от collector.

## Артефакты и дальнейшее исследование

До Job: actual preflight/probes/storage, sealed config/plan/manifest ZIP. После: raw source hashes, GC counts и histograms, CPU/throttle/heap/memory, completion/error/goodput, actual nominal-vs-delivered work caveats; машинный CSV и научный график с provenance. Не интерпретировать одно окно как доказательство causality или алгоритмического превосходства.

Общий максимум60000scheduled arrivals и приблизительно18MiB request logs по прежним~290bytes/arrival — только оценка хранения; bytes CPU-профиля не гарантируют размер ALLOCATION rows. MainB97/repeats/storage архивирование и independent validation/statistics остаются отдельными обязательствами. После пилота — fixed-rate independent repeats/variance и подтверждающий протокол, а не бесконечная подгонка нагрузки.

Текущий gate: Docker/кластер должны восстановиться и fresh preflight пройти. Этот план сам по себе не утверждает наличия новых JVM измерений или готовых runtime configs.
