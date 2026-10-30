---
tags: [experiments, cpu, slo, code, defense]
aliases: [Почему низкий p95 не гарантирует хорошее обслуживание]
status: actual-cpu2-prefix-verified
created: 2026-10-30
---

# CPU2M: насыщение и потеря completion

Связи: [[59_CPU2M_калибровка_и_исходы]], [[58_CPU_результаты_и_нулевые_GC_события]], [[56_Результаты_пилота_и_независимые_метрики]].

Реальный Job e785a125-4502-4a77-a2de-cf5df59fdf39 завершился2026-10-29T10:47:19Z с Failed/BaselineRejected; контейнер exit3/restarts0. Серия выполнила три calibration attempts, три observations, ноль model failed_trials. Первые два окна приняты, третье отклонено только по completion_slo. Это предусмотренная остановка по ограничениям, а не успешное завершение Job.

| RPS | Success / scheduled, measure | p95 / p99 ms | CPU cores | Max throttled periods | Исход |
|---:|---:|---:|---:|---:|---|
|200|12000/12000|5.622 / 5.988|0.751672|0%|accepted|
|400|24000/24000|34.102 / 59.661|1.500312|64.26%|accepted|
|800|31931/48000|92.962 / 101.672|1.927553|100%|slo_rejected|

## Почему p95 недостаточно

> [!theory]
> На800RPS completion=31931/48000=0.66522917, error=0/31931=0. Генератор пропустил16069arrivals до начала HTTP из-за своих bounded admission/concurrency/scheduler правил. Они учитываются в scheduled и completion, но не в распределении HTTP latency. У всех начатых запросов HTTP outcome success; p95<200ms не исправляет потерю трети запланированной работы. Нельзя называть dropped arrivals серверными HTTP ошибками.

Observed goodput в этом measured окне31931/60=532.1833requests/s. Это результат конкретного генератора concurrency32/timeout5s, Service routing и среды; не универсальная максимальная пропускная способность JVM. Shared DockerVM, warmed ascending sequence, elapsed time/JIT и отсутствие независимых повторов ограничивают причинные выводы. Равномерное распределение запросов между Pod не доказано.

Средний CPU на800RPS равен96.3777% суммы двух limit. Max throttled fraction1 означает, что в выбранной series все соответствующие CPU periods содержали throttling; это не означает100% времени без CPU. На400RPS throttling уже наблюдается при суммарном среднем75.0156%limit: агрегированное среднее не исключает per-Pod/временные локальные ограничения.

## Целостность и безопасная остановка

Coverage1 во всех трёх окнах; restart/OOM deltas0. Both JVM identities и actual128/512MiB heap,500/1000mCPU,512/1024MiB RAM не менялись. Baseline route не изменял ресурсы, поэтому прекращение трафика не называется ресурсным rollback. Всего45330warmup successes и67931measured successes; planned56000+84000, dropped10670+16069, started failures0.

> [!code]
> `verify_cpu2_prefix.verify` сверяет bytes план/config/manifest с PRE-creation seal, canonical policy с сохранённой session, actual rate contexts/CPU2M headers, constant resources/cohort и независимую Prometheus arithmetic. Он использует независимый `classify`, сверяет keep_candidate и first rejection stop, затем Job terminal/CLI BaselineRejected. В отличие от старого successful-sweep аудитора он принимает пригодное SLO-rejected последнее окно. Неожиданные missing/invalid/safety outcomes блокируют научную интерпретацию и требуют отдельной диагностики; этот verifier не объявляет их проверенными.

Raw/replay/kernel/quantile audit и final actual API/JVM/kernel proof PASS. Экспорт10files41046695bytes/gzip5005066bytes; helper удалён по UID precondition, исходный PVC сохранён. Request logs40600709bytes/140000scheduled=290.005bytes/arrival. Это denominator scheduled, включая dropped; не bytes/success. Большие исследования по-прежнему требуют проверенной archive/retention стратегии.

График `artifacts/figures/cpu2-pilot/cpu2-pilot.png` и SVG построены из independently audited CSV: отдельные latency/CPU/completion/throttle панели, SLO thresholds и видимое rejected окно. Dropped не замаскированы низким percentile. Все численные источники и output hashes сохранены в provenance, PNG визуально проверен. График не содержит CI или сглаживания; линии соединяют точки.

> [!exam]
> Почему failed_trials0 при Failed Job? Валидное плохое окно стало observation. Baseline не прошёл ограничения, поэтому controller запретил exploration и завершил CLI с BaselineRejected. Необходимо отдельно назвать quality, feasibility, model resolution и process status.

Следующий этап: allocation/GC и независимые fixed-rate repeats с заранее фиксированными условиями; затем confirmatory protocol и равные бюджеты сравнения методов. Эта серия локализует наблюдаемую потерю completion между проверенными400 и800RPS при CPU2M, но не оценивает точный порог, дисперсию или преимущество алгоритма.
