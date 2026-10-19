---
tags: [grafana, prometheus, observability, validation, code]
aliases: [Проверка панелей Grafana]
status: live-and-visual-verified
created: 2026-10-19
---

# Grafana и проверка данных

Связи: [[23_OTLP_и_единый_идентификатор_JVM]], [[13_Prometheus_API_и_качество_данных]], [[15_Окно_телеметрии_и_полнота]], [[02_Ресурсы_Kubernetes]], [[05_Вопросы_защиты]].

> [!theory]
> График красивой формы не доказывает правильность метрики. Нужны источник, единица, labels, операция агрегации и временные границы. Серверная длительность admitted workload отличается от end-to-end latency генератора; CPU limit отличается от usage; working set отличается от heap. Подписи панелей должны сохранять эти различия.

## Три dashboard

1. JVM Research Runtime: heap used/committed/max, non-heap, workload allocation counter rate, записанные GC pauses и p99, retained bytes, threads, inflight.
2. JVM Research Kubernetes Resources: usage/requests/limits CPU и памяти, CFS throttled periods, server completions/duration/rejections, restarts/readiness.
3. JVM Research Telemetry Pipeline: direct/OTLP для одного JVM UUID, source age, delivery rate, scrape health, Collector accepted/refused points/RSS и текущие JVM без OTLP.

Каждый содержит8панелей. Переменные выбирают Prometheus datasource, target Pod и полный process UUID. История предыдущих Pod остаётся видна в выбранном time range; их нельзя объединять в один стабильный процесс.

## Математика запросов

Для bucket counter $B_p(b,t)$ с верхней границей $b$ сначала вычисляется скорость и складываются события с одинаковой границей:

$$H_p(b)=\sum_{labels\setminus\{pod,le\}}rate(B_p(b,t)).$$

Затем histogram_quantile строит оценку квантиля из $H_p$. Усреднение готовых p99 разных Pod не восстанавливает общий p99. При нуле событий квантиль неопределён: сохраняем gap. `or vector(0)` здесь запрещён, потому что выдал бы отсутствие наблюдений за нулевую задержку.

Для CFS показана доля периодов с throttling:

$$T_p=\frac{rate(N_{throttled,p})}{rate(N_{periods,p})}\cdot100\%.$$

Она не равна проценту потерянного CPU time. Working set берётся из cAdvisor, requests/limits — из kube-state-metrics. Allocation panel использует workload_allocated_bytes_total; производная heap used не заменяет счётчик аллокаций. Gauge GC pause time ms/s не называется throughput или CPU share.

Missing-process panel использует `group by(jvm_run_id)(direct) unless on(jvm_run_id) group by(jvm_run_id)(OTLP)`. Значение1 означает отсутствующую доставку текущего процесса. Пустой результат означает отсутствие найденных пропусков при наличии direct source; scrape health и source age показываются рядом. Не создаётся фиктивный ноль при полном исчезновении источников.

## Связь с реализацией

> [!code]
> `build_dashboards.py::panel` задаёт datasource, единицу, legend и явные gaps. `dashboard` назначает стабильные UID/id/grid и переменные. `dashboards` хранит reviewed PromQL с отдельными source selectors. JSON — воспроизводимый вывод генератора; редактировать следует его. Тест сравнивает committed JSON с генератором и проверяет существенные invariants quantile/source separation.

`verify_monitoring.py` provision ConfigMap с grafana_dashboard=1. Проверка ждёт не только наличия UID: title/unit/PromQL signature реально загруженных панелей должна совпасть с исходниками. Затем каждый expression выполняется на настоящем Prometheus. Значения NaN разрешены как диагностируемые gaps в UI; строгий optimizer measurement parser обрабатывает их иначе и не учится на нечисловом результате.

В rund837fe6a070f все34query прошли без warning; runtime/ресурсные панели имели данные двух фактических Pod. Missing-OTLP vector был пустым. Само наличие200 от API не считается визуальной проверкой.

`render_grafana.mjs` использует свежий headless Chrome profile, scoped login cookie и блокирует внешний browser traffic. Секрет читается только в память, не попадает в URL, скриншоты или evidence. PNG+DOM+pageerrors+query errors сохраняются; transport останавливается. Для сигналом завершённого процесса проверяется также signalCode, иначе exitCode=null неверно выглядел бы как живой process.

## Реальная неисправность среды

Первый UI run отрисовал два dashboard, следующие страницы зависали. Previous Grafana logs показали SQLITE_BUSY/database locked и отказ liveness, а container termination reason был Error, не OOMKilled. В monitoring values включены database.wal=true и Recreate для единственного PVC-backed Grafana. PVC и CPU/memory budget сохранены. WAL позволяет read/write взаимодействовать иначе, но не делает SQLite многосерверной HA базой.

Visual run2dcfe336844a PASS:8canvas runtime,8resources,7pipeline и одна ожидаемо пустая missing-process панель; query errors0, client errors0. Все три PNG просмотрены целиком: единицы, подписи и легенды читаемы, перекрытий нет. Это доказательство визуальной пригодности текущих dashboard, не доказательство эффективности оптимизации.

```mermaid
flowchart LR
    J[Reviewed generator] --> F[3 JSON dashboard]
    F --> C[ConfigMap sidecar]
    C --> G[Actual Grafana API signature]
    J --> P[Live Prometheus query checks]
    G --> B[Real browser render]
    P --> B
    B --> V[Inspect every PNG]
    V --> E[Evidence and checkpoint]
```

> [!exam]
> Почему зелёный up gateway недостаточен? Он доказывает доступность scrape endpoint, но source JVM data может устареть или отсутствовать. Почему на missing-process панели No data? При здоровом direct source это ожидаемое отсутствие найденных пропусков, а не подставленный ноль измерения. Почему Grafana restart не следует называть OOM? Причину определяют termination reason, probes, events и logs.

Источники: [Prometheus histogram_quantile](https://prometheus.io/docs/prometheus/latest/querying/functions/#histogram_quantile), [Collector internal telemetry](https://opentelemetry.io/docs/collector/internal-telemetry/), [Grafana database/WAL](https://grafana.com/docs/grafana/latest/setup-grafana/configure-grafana/#database).
