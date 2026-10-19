---
tags: [identity, telemetry, kubernetes, code]
aliases: [JVM run и trial]
status: java-and-jar-verified
created: 2026-10-19
---
# Процесс JVM и испытание

Связи: [[08_Online_обучение_и_дрейф]], [[11_Java_сервис_и_метрики]], [[13_Prometheus_API_и_качество_данных]], [[02_Ресурсы_Kubernetes]].

> [!theory]
> Один процесс может участвовать в нескольких испытаниях. In-place resize меняет ресурсы контейнера без обязательного нового запуска JVM. Поэтому immutable label процесса не должен называться идентификатором текущего испытания.

JVM_RUN_ID является prefix идентичности. JvmIdentity проверяет его длину/алфавит и добавляет UUID при создании bean. И Micrometer, и /configuration используют тот же bean. Даже если Kubernetes перезапустит контейнер с прежним env, новый JVM run получает иной UUID. Process identity стабильна при обычных HTTP-запросах и не создаёт новую series на каждый запрос.

Trial ID остаётся в контроллере и журнале. Для получения измерения нужна связка: trial, фактическая конфигурация, время окна, pod UID, container identity, JVM run. При rollout меняются pod/process, а при in-place resize они могут остаться прежними. Замена пода в окне или restart должны быть явно обнаружены снимками Kubernetes.

```mermaid
flowchart LR
    P[Pod UID] --> J[JVM run UUID]
    J --> T1[Trial 1 window]
    J --> T2[Trial 2 window after resize]
    P --> R[Container restart]
    R --> J2[New JVM run UUID]
    J2 --> T3[Trial 3 after verification]
```

> [!code]
> `JvmIdentity.java` создаёт identity один раз; `TelemetryConfiguration.processIdentity` настраивает registry до регистрации meters. `WorkloadController.configuration` возвращает jvmRunId из того же bean. `JvmIdentityTest` проверяет различие двух экземпляров при одном prefix и запрет небезопасных идентификаторов; HTTP-тест проверяет неизменность при реальной аллокации и совпадение labels.

GC pause histogram включена в application.properties с границами 1, 5, 10, 20, 50, 100, 200, 500 ms и 1 s. Это разрешение диаграммы, не измеренные pause durations. В Prometheus buckets имеют seconds; при выводе p99 в ms результат умножается на 1000. Histogram quantile является оценкой внутри bucket, а не точным списком событий. Эмпирические HTTP p95/p99 генератора, напротив, вычисляются по записанным request latency.

> [!exam]
> Почему одного pod name недостаточно? Имя может относиться к другому процессу после container restart. Нужны pod UID, restart/container identity, process run и точные временные границы. Почему одного trial_id в env недостаточно? Env не меняется при resize уже работающего процесса.

Дизайн: docs/adr/0002-process-and-trial-identity.md. Исторические evidence сохраняют прежние названия полей; новые identity-проверки имеют отдельные phase-4-identity имена.
