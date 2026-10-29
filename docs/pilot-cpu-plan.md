# CPU-пилот: план до нагрузочных результатов

Дата2026-10-29. Exploratory calibration, не confirmatory comparison. Предыдущий MIXED-пилот показал CPUmean~0.4cores при800RPS из limit2; следующий шаг усиливает CPU work, не выбирая победителя оптимизации.

## Начальное состояние и профиль

Сохраняются independent initial Xms128/Xmx512MiB, CPU500/1000m, RAM512/1024MiB на каждый из двух Pod. Повторное operator initialization не требуется, если actual preflight совпадает. JVM продолжают жить после MIXED: это warmed carry-over cohort, не cold-start comparison.

Endpoint profileCPU, cpuIterations1000000, allocationKib0/blockKib64/retainKib0. CPU loop содержит зависимый xorshift/add и возвращает checksum; это100раз больше iterations, чем в прошлом MIXED10000, но не утверждение о100-кратном реальном CPU cost. ProfileCPU не выполняет allocation workload. Источник application.properties задаёт maxCpuIterations2000000; actual JAR hash и отсутствие command/env/config overrides проверяются. Две отдельно записанные per-Pod API-proxy probes должны подтвердить profileCPU/allocatedBytes0/cpuIterations1000000 до pilot Job. Они не являются Service performance samples; после них предусмотрен штатный прогрев.

## Замороженная лестница

Static B5, seed31, deterministic open-loop arrivals, concurrency32/timeout5s;40s warmup+60s measurement, cooldown5s. Каждый новый rate проходит baseline calibration без поиска новых конфигураций.

| Trial | RPS | Scale относительно20RPS | Planned warmup | Planned measured |
|---|---:|---:|---:|---:|
|1|25|1.25|1000|1500|
|2|50|2.5|2000|3000|
|3|100|5|4000|6000|
|4|200|10|8000|12000|
|5|400|20|16000|24000|

Всего planned31000warmup+46500measured arrivals, если весь sweep завершится. Реальные successes/failures/drops устанавливаются только по raw logs. Восходящая лестница по-прежнему смешивает rate и elapsed JVM time; её задача — найти pressure range, не оценить causal effect или variance между независимыми блоками.

## Ограничения и остановка

SLO и data-quality guards не ослабляются: p95<=200ms, error<=1%, coverage>=0.95, completion>=0.99, freshness и exact kernel/restart attribution. Если calibration отвергнута или Job остановлен, сохранить actual attempt count, error/decision/rollback, частичные raw logs и причины. Нельзя пропускать неудобную ступень, снижать SLO или слепо возобновлять оставшиеся rates.

До Job сохранить plan/config hashes, полный created manifest/UID, API/JVM/JAR/kernel preflight, parameter probe records и актуальный free space. Запуск отдельной session с pinned runner07b03/source819e. Во время измерений не выполнять host builds/tests/новые эксперименты. Read-only UID observation и лёгкое ведение документации сохраняются как фоновая активность локального стенда.

После terminal — streaming export, generic raw/replay/kernel/route audit с actual attempt count, finalactual state, независимая Prometheus arithmetic и сверка schedule/query parameters. CPU профиль может дать нулевую GC delta: это надо подтвердить сохранёнными counts, а не подставить из прежнего MIXED. Если все окна успешны — CSV/figure с точными source values без вымышленных CI. Основной протокол остаётся проектом до allocation/GC/warmup/fixed-rate repeats и решения storage/retention.

Оценка размера порядка25MiB при77500arrivals и~292bytes/arrival из MIXED — предварительная, не измеренный CPU dataset. Реальные latency/error строковые поля могут изменить bytes/arrival. B97/repeats здесь не запускаются: request-only projection прежнего800RPS сценария~2.27GB требует отдельного capacity/archival решения.
