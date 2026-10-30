---
tags: [jvm, gc, experiments, code, defense]
aliases: [Частота GC не равна GC p99]
status: three-real-sessions-independently-verified
created: 2026-10-30
---

# Allocation серия: частота GC и percentile

Связи: [[64_Аудит_калибровки_и_порядок_сессий]], [[61_Аллокации_GC_и_номинальная_интенсивность]], [[58_CPU_результаты_и_нулевые_GC_события]].

Третья sessionallocation-7-3/JobUID1a6004a6-fecd-45b7-a0a6-5ae79ba12016 завершиласьComplete2026-10-30T09:19:06Z, принята. Все3sessions завершилисьaccepted: каждая8000warm+12000measured successes, failed/dropped0,coverage1,kernelOOM/restarts0, unchanged JVM cohort и исходные ресурсы. Всего24000warm+36000measured successes. Все наблюденияbaseline, поиск настроек не выполнялся.

| Allocation MiB | p95 ms | CPU cores | GC p99 ms | GC counter increase estimate |
|---:|---:|---:|---:|---:|
|1|2.417263|0.249229|3.035276|172.374526|
|4|3.306632|0.258322|2.094875|682.921508|
|16|5.766194|0.606046|2.856869|1480.390553|

> [!theory]
> GC p99 описывает распределение длительности отдельных пауз, а не количество сборок и не суммарное время, потраченное на GC. Поэтому рост counter increase172→683→1480 при немонотонном p993.035→2.095→2.857ms не противоречив. Нельзя объявить4MiB более выгодным по одному меньшему percentile. Counter increase рассчитан Prometheus с extrapolation: дробные значения не являются восстановленным целым числом events. GC overhead не вычислялся и не равенp99×count.

> [!code]
> Независимый audit_prometheus_window проверил доступность двух gc_count vectors, labels/timestamps и compatible per-Pod cumulative histogram boundaries, соответствие +Inf buckets counters, pooled histogram interpolation и Measurement. Новый allocation auditor сверил policy/header/context, immutable resource/JVM cohort, CLI/Job terminal и recursive accepted predecessors с chronology. Raw counts/quantiles/hash/replay/kernel/route и actualfinalstate отдельноPASS. Поэтому таблица опирается на сохранённые окна, а не номинальную allocation intensity.

Третье окно сохранено8sourcefiles6170179bytes/gzip761568; helper удалён поUID. Observer82206 завершён0. Regression третьегоокна проверяет всюrecursivechain; полныйsuite224PASS9.358s. Engine/source819e и Linuximage07b03 не менялись. SummaryJSON содержит hashes входных proof/operations; данные docs/evidence/phase-7-allocation-1/2/3.

> [!exam]
> Можно ли назвать это тремя независимыми повторами? Нет. Allocation различается, порядок возрастающий, warmed JVM общая. Rate постоянен, но elapsed time/JIT/GC history смешаны с размером. Нужны отдельные фиксированные условия, повторные кампании и заранее заданная инициализация.

Номинальная payload intensity200/800/3200MiB/s не проверенный allocator throughput; request/protocol/JVM overhead и retainedlastblock не обнуляются. Ни один профиль не удерживает большие payload arrays; блоки64KiB не тест humongous16MiB arrays. Ни ресурсная экономия, ни превосходство оптимизатора не доказаны.

Далее: сохранить научные CSV/графики с provenance и визуальнойQA; провести fixed-rate repeats/variance/warmup и заморозить подтверждающий протокол equalbudgets/seeds/initialization. Main comparisons, абляции, drift, validation/CI, XLSX и полный диплом/защита остаются обязательны. Новую лестницу подгонки нагрузки без научной причины не начинать.
