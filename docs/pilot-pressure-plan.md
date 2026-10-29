# Пилот давления: зафиксированный план до новой нагрузки

Дата2026-10-29. Статус: exploratory pilot, не confirmatory comparison. Начальная конфигурация выбрана до запуска: Xms128/Xmx512MiB, CPU requests500/limit1000m, memory request512/limit1024MiB на каждый из двух Pod. Это значения прежнего tracked `infra/optimizer/functional.json`, не минимум J из прежних BO/direct traces. Обоснование: отдельный запас512MiB между heap maximum и memory limit, суммарный CPU limit2cores и RAM limit2GiB в Docker VM с12CPU/7966236672bytes RAM. Три kind nodes разделяют ресурсы одной VM; это не36независимых CPU.

Перед пилотом оператор применяет эти значения через production RolloutActuator, writer Lease и durable journal, сохраняя предыдущую конфигурацию и rollback intent. Это обслуживание без traffic/Measurement/J, а не успешный optimizer trial. Проверяются fresh JVM/Pod identities, restart/kernel counters, spec/status/JAR и VPAOff. Controller startup требует actual configuration==policy baseline; одно изменение JSON без применения к кластеру недостаточно.

## Фиксированный schedule

Метод static, physical budget5, seed29. MIXED: cpu_iterations10000, allocation1024KiB, block64KiB, retain0. Open-loop deterministic arrivals, concurrency32, timeout5s. В каждом trial40s warmup+60s measured; cooldown5s. Параметры предварительного исследования не выбираются по победителю алгоритма.

| Trial | Arrival rate RPS | Scale относительно20RPS | Warmup arrivals | Measured arrivals |
|---|---:|---:|---:|---:|
|1|50|2.5|2000|3000|
|2|100|5|4000|6000|
|3|200|10|8000|12000|
|4|400|20|16000|24000|
|5|800|40|32000|48000|

Планируется62000warmup+93000measured arrivals, если все пять окон завершатся. Не выдавать плановые arrivals за реальные successes. Каждый rate меняет контекст: baseline calibration при новом контексте ожидаема. Эксперимент фиксирует одну конфигурацию; не переключать на random/BO для обхода guard.

## Guards и трактовка отказов

SLO/quality исходной политики не ослабляются ради завершения лестницы: latency p95<=200ms, error<=1%, coverage>=0.95, completion>=0.99, freshness и kernel attribution. BaselineRejected, scheduler drops, timeouts, OOM, telemetry gaps и другие failures сохраняются с raw logs и actual rollback. При автоматической остановке на непрошедшей калибровке не перезапускать оставшиеся rates слепо; сначала установить причину. Не создавать синтетический J для окна без Measurement.

Одна восходящая лестница смешивает rate и предшествующий прогрев. Она не определяет независимо JIT/GC stationarity или дисперсию между кампаниями. По ней выбираются следующие bounded пилоты: фиксированные rates с повторными окнами, другие длительности warmup, CPU/allocation profiles. Confirmatory method order, seeds, число blocks и статистическая процедура фиксируются после пилота до основного сравнения.

## Доказательства и storage gate

До начала сохраняются configuration SHA, manifest, initial JVM/kernel/JAR preflight и environment snapshot. Operator initialization имеет отдельный Journal/report. Затем один new session/Job, exact UID, terminal export через streaming и независимые raw counts/quantiles/kernel/route/hash-chain проверки. Все фактические arrival scales должны совпадать с таблицей. Repeat той же конфигурации не означает cached measurement.

Оценка порядка объёма до запуска:155000arrivals, raw request logs порядка160MiB при~1KiB/запись, плюс WAL/telemetry; это estimate, не измеренный размер. Перед запуском проверить свободное место фактического PV filesystem и минимум512MiB headroom. PVC request1GiB сам по себе не доказывает реальный свободный объём. После пилота вычислить actual bytes/arrival и projected storage для B97/repeats, до больших кампаний решить объём PVC/host и retention с проверенными архивами. Большой80MiB transport corpus не заменяет этот расчёт.

Здесь нет вывода об эффективности оптимизации. Предварительные unit/typing проверки preparation code допускаются до нагрузки; во время измерений избегать новых host builds/tests/экспериментов и записывать известную фоновую активность. ОС и сервисы локального компьютера остаются источником угроз валидности.
