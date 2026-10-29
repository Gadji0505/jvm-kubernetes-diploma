---
tags: [experiments, pilot, jvm, gc, prometheus, code]
aliases: [Почему ноль GC не означает p99 равный нулю]
status: actual-cpu-sweep-and-zero-gc-independently-verified
created: 2026-10-29
---

# CPU результаты и нулевые GC события

Связи: [[57_CPU_профиль_и_новая_лестница]], [[56_Результаты_пилота_и_независимые_метрики]], [[55_Независимый_baseline_и_пилот_давления]], [[54_Потоковый_экспорт_без_ограничения_логов]].

## Реальный CPU1M sweep

Job UID5af81bdd-42fd-48f6-a0d7-cbc80a24d641 завершился за533s. Пять attempts/observations,0failed trials/pendingnull, exit0/restart0. Все mode/route baseline: новый rate калибрует контекст, настройки не ищутся и не меняются. Сохранились independent initial128/512heap500/1000m512/1024MiB и обе JVM/Pod/container identities.

| RPS | Measured successes | HTTP p95 ms | HTTP p99 ms | CPU cores, сумма | GC p99 ms | Max throttle |
|---:|---:|---:|---:|---:|---|---:|
|25|1500|4.932017|5.240115|0.064684|Не оценивался: GC increase0|0|
|50|3000|4.695499|5.108948|0.122661|2.093656|0|
|100|6000|4.029852|4.333657|0.229443|2.093656|0|
|200|12000|3.928694|4.251474|0.443738|2.093656|0|
|400|24000|3.694545|3.922874|0.796680|2.091908|0|

Итого31000warmup+46500measured successes=77500. Failed/dropped/restarts/kernelOOMdelta0,13/13fresh telemetry steps/coverage1 в каждом окне. Raw count/quantile/hash-chain/model/ledger/route/kernel audit прошёл; API/JVM/kernel finalstate отдельно подтверждён. Streaming сохранил12source files23565197bytes/gzip2990279bytes и удалил helper по UID precondition.

## Параметры запроса проверяются вместе с rate

> [!code]
> `verify_pressure_pilot.verify(..., kind='cpu')` читает sealed CPU ZIP вместо MIXED snapshot. Проверяются raw plan/config hashes, canonical policy, CLI schedule, stage profile/iterations/allocation/retain и фактический LoadContext. Для каждого окна header соответствующего requests.jsonl должен точно совпасть с scaled TrafficStage и RunnerOptions. Поэтому одинаковые RPS не могут скрыть другой cpuIterations. Существующая MIXED ветка сохраняет прежние строгие проверки.

Новый CPU CSV содержит gc_events_increase, вычисленный из сохранённого gc_count vector. `audit_prometheus_window.verify` независимо подтверждает численные reductions; production collector не вызывается. Unit negative case меняет raw CPU iterations в отдельной копии: auditor отвергает заголовок до выдачи PASS. Другой тест отвергает MIXED plan для CPU campaign.

## Нулевое количество событий и отсутствующая метрика — разные случаи

В первом measured окне оба JVM gc_count vector доступны и равны0. Их labels/timestamps/cohort проверены. Collector явно записывает gc_pause_p99_ms=0 как конвенцию **при подтверждённом отсутствии событий** и не запрашивает buckets. Если gc_count отсутствует, независимый audit отказывает; неизвестные данные не подменяются нулём.

> [!theory]
> Перцентиль требует распределения наблюдений. Если GC-событий не было, распределение длительностей GC пусто. Из этого нельзя получить утверждение «99%пауз не дольше0ms». Правильная визуальная трактовка: p99 не оценивался. Нулевой counter при доступной корректной метрике — наблюдение, а не missing data.

Поэтому `plot_cpu_pilot.py` не рисует точку GC p99 при25RPS. Внутри renderer используется NaN только для разрыва линии; в сохранённых numerical source values остаются реальные counter0 и Measurement convention0. JSON provenance не содержит NaN. Нигде не создаётся вымышленная JVM-пауза.

Позже gc_count increase положителен:2.1819/2.1819/5.4548/9.8186. Это extrapolated estimates Prometheus, не целые восстановленные events. Похожие p99 около2.09ms отражают histogram bucket resolution и малую выборку; они не доказывают одинаковые реальные длительности всех GC пауз.

## Давление и ограничения вывода

При400RPS CPUmean0.79667986cores составляет39.83399% общей quota2cores. В сохранённых fresh5s grid samples throttle fraction0. Эти данные не показывают насыщения по среднему CPU в диапазоне25–400RPS, но не исключают очень коротких событий между наблюдениями.

Падающая latency не доказывает полезность увеличения нагрузки: одна возрастающая серия смешивает rate с elapsed JVM time, warmed history и прочими временными эффектами. Это не paired CPU-vs-MIXED comparison: workload/rates/seeds различаются. J при постоянных requests остаётся0.4+0.001L95; снижения ресурсной цены не было.

## Проверки, график и источники

Четыре новых tests на реальных CPU данных проверяют frozen workload/counts, доступные zero-GC counters против missing counters, повреждённый raw header и чужой MIXED snapshot. Вместе с четырьмя прежними MIXED checks:8PASS0.297s. Полный unit-набор207PASS8.773s, strict auditor/оба renderer0errors. Core/source819e не менялся; новый полный HTTP regression не заявляется.

`artifacts/figures/cpu-pilot` содержит300dpiPNG/SVG, provenance и dependency lock. Проверены4панели, подписи/единицы/шкалы, отсутствие clipping, осмысленное отсутствие GC-точки и отсутствие выдуманных CI. Source CSV/proof hashes неизменны. Analysis environment отделён от pinned optimizer runtime; общая типизированная граница Matplotlib styles переиспользуется без изменения численных проверок.

CPU request logs22850109bytes/77500arrivals=294.840116bytes/arrival. Для гипотетического B97@800RPS/100s это request-only projection~2.29GB, не измеренный CPU@800 dataset и не оценка его latency. Большие серии требуют capacity/архивирования/retention и независимых блоков; one-run картинка этого не заменяет.

```mermaid
flowchart TD
    A[Сохранённый gc_count vector доступен] --> B{Сумма increase больше 0?}
    B -->|Да| C[Проверить buckets и рассчитать histogram p99]
    B -->|Нет| D[Конвенция Measurement0, percentile не оценивался]
    D --> E[На графике нет точки p99]
    F[Counter отсутствует] --> G[Audit FAIL, не подставлять 0]
```

## Следующий bounded pilot

Для поиска pressure knee разумен отдельный заранее зафиксированный CPU2M pilot в пределах source maximum2000000 с rate200/400/800RPS и прежними safety guards. Это новый workload/config/session. Последняя ступень может нарушить SLO/quality: нужно заранее поддержать audit успешного prefix и failed attempted window, сохранив actual attempt count, raw logs и rollback, а не ослабить текущий successful-sweep verifier. Перед запуском повторно подтвердить accepted parameters и headroom.

Далее необходимы allocation/GC profile, warmup studies и independent fixed-rate repeats. Только после этого фиксируются основной сравнительный протокол и число повторов. Здесь не доказано преимущество какого-либо optimizer.

> [!exam]
> **Почему Measurement хранит0, а график не рисует GC p99?**0 — явная протокольная конвенция при подтверждённых zero events; percentile пустого распределения не интерпретируется как0ms. **Отсутствие throttling в samples доказывает его полное отсутствие?** Нет: результат ограничен сохранённой временной сеткой и определением метрики.
