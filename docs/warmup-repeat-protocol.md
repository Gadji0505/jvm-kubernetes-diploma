# Протокол exploratory warmup и межзапусковой вариативности

Дата2026-10-30. Редакция2 ДО любых warmupданных: прежние10/40/80s отменены после строгой проверки RunConfiguration (warmup>=rate_window30s+step5s). Историческаяредакция1 иschedule сохранены в docs/state-history/warmup-protocol-v1; никакихJobs по ним не создавалось. Guardнеослаблен. Новые40/80/160s фиксируют допустимые условия; это изменение плана до эксперимента, не подгонка результатов. Этот этап не сравнивает оптимизаторы. До Job необходимо завершить и проверить execution driver, immutable configs/manifests и seal всех условий. Сохранённый schedule — план, не результаты и не доказательство достаточности прогрева.

## Вопрос и единица наблюдения

Оценить чувствительность фиксированных workload к40/80/160s прогрева и разброс между новыми JVM. Один экспериментальный run — новый deployment-level cohort из двух Pod плюс60s измерения. HTTP requests, два Pod и Prometheus samples не независимые повторения. Пять последовательных временных blocks содержат по шесть treatments: два workload × три warmup. Это30запланированных runs, по5run-level наблюдений на treatment. Пять blocks — ограниченный разведочный бюджет, не power calculation и не гарантия точного CI.

Workloads взяты из реально допустимых pilot points: CPU2000000iterations/allocation0 при400RPS; ALLOCATION16384KiB/cpuIterations0 при200RPS. Block64KiB/retain0, deterministic open-loop/concurrency32/timeout5s. StaticB1, measurement60s/cooldown5. Baseline каждый Pod Xms128/Xmx512MiB,CPU500/1000m,RAM512/1024MiB,G1. Runner07b03/source819e. Cold heap/native state и application startup readiness фиксируются actual API/JVM/kernel; source/runtime сохраняются.

Перед КАЖДЫМ run новая cohort через production Lease/RolloutActuator128→192→128MiB, без traffic/model observation/J. Две maintenance операции не включаются в trial budget или HTTP data, но их walltime/events сохраняются. Новые final Pod/container/JVM identities должны отличаться от предыдущего run; restart/OOM0. Один readiness/preflight не доказывает JIT steady state. Не выполнять workload parameter probes после fresh initialization: они уже проверены предыдущими pilots и создавали бы дополнительный неучтённый прогрев. Обычные readiness/metrics requests неизбежны и документируются. Отсчитывать lag от completed_at final accepted128MiB snapshot до warmup.started_at: допустимо0<=lag<=60s. Проверитьdeadline доJob и фактическийlag послеокна; превышение означает нарушенный initialization protocol, данные сохранить и остановитькампанию, не считать run корректным warmup treatment. Запретить сторонний workload/host builds/tests во время measurement.

## Порядок и seeds

`scripts/warmup_schedule.py`: order seed79031, Python random.Random.shuffle внутри каждого block; serialized order authoritative. Traffic seed1000+block для CPU,2000+block дляALLOCATION, одинаков для трёх warmup данного workload/block. Разные blocks имеют разные traffic seeds. Search seed равен traffic seed, хотя static не ищет candidates. Block1 полностью завершается доblock2. Не переставлять treatments после получения данных. Новые30sessions без reuse старых journals. Всего planned1380000arrivals:540000measure+840000warmup; не называть их successes до фактических результатов.

Новые JVM уменьшают carry-over приложения, randomization распределяет временные помехи; общая DockerVM/OS/filesystem/cache и соседние процессы не превращаются в независимое железо. Сохраняются host resource fingerprint/timestamps, startup/lag и фактический offered/delivered rate. Результаты старых warmed sweeps в эти5blocks не включаются.

## Outcomes, остановки и отсутствующие данные

SLO/quality неизменны: p95<=200ms,error<=1%,completion>=99%,coverage>=95%,started>=100,duration>=30s,staleness<=30s; collector selection15s; OOM/restarts0. Baseline SLO rejection — содержательный outcome, не основание удалить run. В отличие от ascending allocation ladder, здесь при valid latency/error/completion rejection завершается только текущий B1, данные сохраняются, следующий treatment допускается после новой безопасной cohort и аудита. Это правило фиксируется до данных, не вводится для обхода неудобного результата.

При OOM/restarts, missing/invalid telemetry, API/Lease/recovery/hash failures или unsafe final state остановить кампанию и диагностировать. Никаких автоматических замен/повторного seed/продления окна ради PASS. Unmeasured slot не получает искусственный J или latency. После явной проверенной remediation допустимо продолжение оставшегося serialized suffix с сохранением всех failed slots и interruption; исходный failed slot не заменяется. Итоговый отчёт показывает30planned slots, actual attempts, completed measurements и причину каждого пропуска. Если невозможно безопасно продолжить — публикуется фактический prefix.

## Метрики и план анализа

Сохранить per-run HTTPp95/p99/error/drop/completion/goodput, CPU/throttle/heap/memory, GCcounts/histograms, kernel deltas и source fingerprints. Primary descriptive response — client-side p95 каждого60s окна; completion/SLO всегда публикуются рядом. Качество данных и SLO feasibility — разные признаки. Valid infeasible windows включаются в численные описания и отдельно помечаются; отсутствующие значения не подставляются и не прячутся в accepted-only sample.

Для каждого из6treatments показать все5run values, mean, sampleSD(ddof1), CV=SD/mean при положительном mean и числоavailable/5. Pooled HTTP percentile из объединённых requests, если рассчитан, явно отличается от mean(run p95). Между warmup сравнивать поblock paired log ratios p95(40)/p95(160) иp95(80)/p95(160) отдельно для каждого workload. При пяти пригодных полных парах дополнительно допустим approximate95%t interval для среднего log ratio с4df и exp обратно для geometric ratio, с явным предположением о независимости blocks и приблизительно нормальных log differences. При неполных парах только rawpairs/описание; никаких p-values или claims эквивалентности. Smalln не позволяет надёжно проверить нормальность; интервалы разведочные, не подтверждающее доказательство. Никакой posthoc выбор части seeds.

Внутри каждого measured окна дополнительно сравнить p95 первых30s и последних30s по исходным scheduled timestamps, с тем же latency/count handling. Split-window diagnostic не независимые repeats и не полноценный changepoint/steady-state detector. До результатов practical tolerance5% фиксируется как инженерное решение: shortest из40/80s может быть выбран для main protocol только если все5runs проходят SLO, median absolute paired p95 difference от160s<=5% и median absolute first/last-half p95 difference<=5% для ОБОИХ workloads.160sreference тоже должен пройти SLO иhalf-window diagnostic. Если короткие не проходят, но160s проходит — выбрать160s; если160s не проходит — не объявлять steady state, новый longer-warmup protocol до новых данных. Эти правила не доказывают статистическую эквивалентность или универсальную длительность прогрева.

Использовать observed run-level variance для последующего планирования main blocks; число main repeats/primary comparisons/CI фиксировать отдельно до confirmatory data. Даже нулевая samplevariance в5runs не означает отсутствие noise.

## Доказательства и ресурсный gate

До первого run: protocol+schedule+allconfigs/manifests+driver/source/runtime hashes в PRE-creation seal. Gate min2GiB свободного host/PV места и оценка всей remaining series, а не только одного Job. Предварительный request-only1380000×~290bytes≈400MB — оценка по прошлым logs, не размер будущей dataset; source/host/PVC копии учитываются отдельно. БольшиеmainB97 по-прежнему требуют verified compressed archive/rehydration/retention.

После каждого run: owned Job/PodUID/terminal/logs, readonly stream export, generic raw/replay/runtime/kernel/route audit, actual final state и specialized frozen workload/warmup/initialization/order/outcome audit. Всеfailure slots видны. CSV/XLSX/plots сsourcehashes ичислом deployment-level runs; никакой выдуманной статистики.

## Первичные источники и границы применения

NIST описывает блокирование как контроль части nuisance variation и рандомизацию оставшегося порядка; здесь временной block используется как прикладной дизайн, а не гарантия независимости: [Randomized block designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri332.htm).

Формаt interval mean±t×s/√n и частотная интерпретацияCI: [NIST Confidence Limits for the Mean](https://www.itl.nist.gov/div898/handbook/eda/section3/eda352.htm). Применение кpaired log differences — наша спецификация анализа; smalln/assumptions обозначены выше.

ПоведениеJIT warmup не следует автоматически считать выходом на устойчивый максимум: [Barrett et al., Virtual Machine Warmup Blows Hot and Cold, OOPSLA2017](https://soft-dev.org/pubs/html/barrett_bolz-tereick_killick_mount_tratt__virtual_machine_warmup_blows_hot_and_cold_v6/). Работа исследует другой benchmark/VM набор; её численные результаты не переносятся на наш Java21service. Проверка40/80/160s и5% tolerance — наши заранее выбранные exploratory условия, не рекомендация авторов статьи.
