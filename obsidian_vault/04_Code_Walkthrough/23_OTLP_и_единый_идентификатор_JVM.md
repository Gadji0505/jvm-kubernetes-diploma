---
tags: [java, micrometer, otlp, opentelemetry, identity, code]
aliases: [OTLP и процесс JVM]
status: live-transport-verified
created: 2026-10-19
---

# OTLP и единый идентификатор JVM

Связи: [[14_Процесс_JVM_и_испытание]], [[11_Java_сервис_и_метрики]], [[15_Окно_телеметрии_и_полнота]], [[24_Grafana_и_проверка_данных]], [[21_Rollout_JVM_и_закрепление_ресурсов]].

> [!theory]
> Micrometer измеряет события внутри приложения, OTLP задаёт формат и транспорт этих событий, Collector принимает и экспортирует их дальше. Один и тот же счётчик можно доставить двумя путями. Это повышает проверяемость, но не превращает одно событие в два. При рестарте Java в прежнем Pod нужен новый process UUID: Pod UID сам по себе недостаточен.

```mermaid
flowchart LR
    I[JvmIdentity prefix плюс UUID] --> C[configuration]
    I --> M[Micrometer common jvm_run_id]
    I --> R[OTLP service.instance.id]
    D[Downward API Pod UID/name/namespace] --> R
    M --> P[Prometheus registry]
    M --> O[OTLP registry]
    R --> O
    P -->|job target| Q[Prometheus]
    O -->|HTTP protobuf| G[Collector]
    G -->|otel_ metrics job target-otel| Q
    G -->|self metrics job otel-collector| Q
```

## Конфигурация и смысл единиц

> [!code]
> `ProcessOtlpConfig` проверяет endpoint: HTTP(S), реальный host, допустимый port, точный /v1/metrics, отсутствие credentials/query/fragment. Период экспорта ограничен1–60s. `values` обслуживает OtlpConfig defaults; неизвестный ключ возвращает null, чтобы библиотека использовала документированный default, а не выдуманную настройку. `resourceAttributes` возвращает неизменяемый Map с тем же JvmIdentity, что использует MeterRegistryCustomizer.

Фиксированы cumulative temporality, batch1000 и baseTimeUnit.SECONDS. Для счётчика $C(t)$ публикация передаёт накопленное значение, а не только события текущего интервала. Пример скорости:

$$r(t)\approx\frac{C(t_2)-C(t_1)}{t_2-t_1}.$$

Prometheus rate обрабатывает resets; идентификатор нового процесса дополнительно отделяет series. Гистограммные границы GC передаются в секундах:1ms=0.001s. Нельзя читать0.001 как миллисекунды или автоматически переносить default Micrometer OTLP time unit в сравнение с Prometheus.

`TelemetryConfiguration.processOtlpConfig` создаётся только при management.otlp.metrics.export.enabled=true. Local JAR по умолчанию не отправляет данные неизвестному localhost collector. Helm включает экспорт и задаёт URL/step. `boundedOtlpSender` использует актуальный HttpSender constructor с1s connect/2s read и Proxy.NO_PROXY. Deprecated timeout getters PushRegistryConfig не управляют новым sender API; первый compiler run обнаружил устаревшее использование, оно исправлено без подавления warnings.

## Проверка пакетов и аварии

`OtlpIntegrationTest` поднимает настоящий JDK HttpServer и Spring Boot HTTP приложение, выполняет allocation workload и разбирает реальные protobuf ExportMetricsServiceRequest. Проверены resource service.instance.id, k8s.pod.uid, point jvm_run_id, JVM gauge, положительный GC count и явные bucket bounds. Затем receiver отвечает503; приложение продолжает успешно выполнять CPU workload. После восстановления receiver cumulative completed counter возрастает и process UUID сохраняется. Это protocol fixture вокруг настоящей реализации, не mock бизнес-логики.

`smoke_otel.py` запускает готовый JAR и настоящий pinned Collector в своём ограниченном контейнере. Проверяет Prometheus text output, workload counter≥24, GC buckets, memory и resource labels; сохраняет source JAR SHA и удаляет только свой container/process. Runа6714f1730a9 PASS. Java suite19tests без failures/errors/skips.

## Collector и реальные Kubernetes labels

`collector.yaml` задаёт memory_limiter перед batch. Request body≤4MiB, batch≤2048, cache expiry20s. Exporter добавляет префикс otel_ и сохраняет source timestamps. Kubernetes resource attributes становятся k8s_pod_uid/name/namespace_name. Point jvm_run_id уже существует; добавление такого же resource constant label создало бы дубликат имени.

Exporter сопоставляет service.instance.id с instance. Prometheus scrape задаёт свой instance, поэтому исходный process instance в наблюдаемом результате называется exported_instance. Аналогично exported_job сохраняет исходное service.name, а job=target-otel задаёт наш ServiceMonitor. Это проверено на реальном стенде, а не угадано по документации.

`verify_monitoring.py::verify_identity` получает фактический RuntimeReader snapshot, отправляет workload каждому Pod и ждёт новых cumulative counters относительно начального значения. Отдельно проверяет Pod UID/name, jvm_run_id и exported_instance. Проверка не требует мгновенной доставки: OTLP step + batch + scrape создают задержку. Первый live run проверял counter слишком рано и сохранён как FAIL; readiness теперь явно ждёт доставки. В rund837fe6a070f обе JVM прошли проверку без restart/config change между snapshots.

$$age(t)=t-t_{source},\qquad age\in[-2,15]\text{ s в функциональной проверке}.$$

Нижняя граница допускает небольшой clock skew, верхняя ограничивает pipeline lag. Это локальный acceptance threshold, не универсальный стандарт OTel. Оптимизатор пока использует отдельно проверенный direct job=target; OTLP не подменяет источники в обучении неявно.

> [!exam]
> Почему не сделали отдельный случайный UUID для OTLP? Тогда одинаковые события нельзя было бы строго сопоставить с /configuration и direct metrics. Почему не использовали только Pod UID? Потому что Java может перезапуститься внутри того же Pod. Почему нельзя сложить direct и OTLP counters? Это две доставки одного измеренного события.

Источники: [Micrometer OTLP1.15](https://docs.micrometer.io/micrometer/reference/1.15/implementations/otlp.html), [current sender source1.15.12](https://github.com/micrometer-metrics/micrometer/blob/v1.15.12/implementations/micrometer-registry-otlp/src/main/java/io/micrometer/registry/otlp/OtlpHttpMetricsSender.java), [Collector Prometheus exporter](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.163.0/exporter/prometheusexporter/README.md).
