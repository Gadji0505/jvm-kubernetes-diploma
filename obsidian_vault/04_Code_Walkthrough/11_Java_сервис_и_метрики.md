---
tags: [java, spring, micrometer, code, integration]
aliases: [Разбор target service]
status: jar-verified
created: 2026-10-19
---
# Java сервис и метрики

Связи: [[10_Профили_нагрузки_и_флаги]], [[04_Архитектура_и_код]], [[09_Журнал_и_восстановление]], [[05_Вопросы_защиты]], [[39_Построчный_разбор_Java_нагрузки]].

> [!theory]
> Счётчик созданных payload bytes и gauge удерживаемых bytes отвечают на разные вопросы. Counter монотонно растёт в пределах процесса; gauge может уменьшаться после eviction/clear. Histogram содержит распределение длительностей, необходимое для квантилей. Среднее не заменяет p95/p99.

## Исходники по порядку чтения

`TargetApplication` запускает Spring и регистрирует конфигурационные свойства. `WorkloadLimits` — record с валидируемыми пределами запросов, retained capacity и числом одновременно исполняемых workload. `WorkRequest.validate` проверяет диапазоны и разрешает retainKib только в RETENTION profile; некорректный запрос отвергается до получения permit.

`RetentionStore.add` проверяет размер блока, удаляет старые блоки, пока хватает capacity, добавляет новую ссылку и обновляет byte accounting под одним monitor. `clear` возвращает освобождаемое число байт. Это число удалённых сильных ссылок из хранилища, а не обещание немедленного возврата того же объёма памяти ОС.

`WorkloadService` регистрирует конечное число meter series, по одной profile label на enum-значение. Semaphore.tryAcquire ограничивает in-flight работу и возвращает отказ без очереди внутри сервиса. Очереди HTTP-сервера существуют отдельно, и генератор нагрузки должен измерять end-to-end latency. Inflight gauge изменяется только после permit. Timer.Sample прекращается и permit освобождается в finally даже при исключении.

В allocation loop размер блока ограничен blockKib и remaining. Если нужен retention, блок дополнительно ограничивается retainRemaining и capacity, чтобы ни лишние байты, ни огромный блок не нарушили договорённость. Touch loop формирует checksum и трогает память. Volatile escape создаёт наблюдаемую ссылку. Счётчик allocated увеличивается на размер каждого payload block. CPU loop возвращает детерминированный результат для seed и параметров. Completed counter увеличивается после всей успешной работы.

`WorkloadController` предоставляет /work, DELETE /retained и /configuration. Последний читает реальные MemoryMXBean и GarbageCollectorMXBeans; он не возвращает заранее заданный Xmx. ApiErrors преобразует invalid workload в 400, перегрузку по permit — в 429 с Retry-After. Ошибки численного parsing и enum binding обрабатывает Spring и также возвращает 400.

## Метрики

| Ряд Prometheus | Тип | Интерпретация |
|---|---|---|
| workload_requests_completed_total | Counter | Успешно завершённая payload-работа по profile |
| workload_requests_rejected_total | Counter | Отказ по concurrency limit |
| workload_allocated_bytes_total | Counter | Явно созданные payload arrays |
| workload_retained_bytes | Gauge | Текущее удержание FIFO |
| workload_inflight | Gauge | Работа после получения permit |
| workload_duration_seconds_bucket | Histogram | Внутреннее время сервиса; не всё сетевое время |
| http_server_requests_seconds_bucket | Histogram | Измерения HTTP внутри приложения |
| jvm_memory_used_bytes | Gauge | Память JVM по area/pool, не память контейнера |

Common tag jvm_run_id создаётся JvmIdentity из prefix JVM_RUN_ID и UUID процесса; он совпадает с /configuration.jvmRunId и сохраняется между испытаниями без рестарта. Trial history привязывается к нему через точные окна и Kubernetes identities, см. [[14_Процесс_JVM_и_испытание]]. Не следует помещать seed, полный URL и произвольные user inputs в labels: это раздувает cardinality.

> [!code]
> 13 JUnit-тестов: RetentionStoreTest (3), WorkloadServiceTest (5), HttpIntegrationTest (5). HTTP-тест запускает настоящий встроенный Tomcat на random port; Mockito исключён из test dependencies. AutoConfigureObservability включён явно, поскольку Spring Boot tests по умолчанию отключали Prometheus export, что реальный тест обнаружил как 404. Отдельный JAR smoke подтвердил 32 завершения и соответствующие counters; доказательство — docs/evidence/phase-3-jar-smoke.json.

Контейнерный smoke дополнительно проверил настоящий образ с non-root UID 999, cgroups v2 memory.max 512 MiB, cpu.max quota/period=1, heap max 256 MiB и доступность 1 CPU внутри JVM. Все 8 HTTP workload запросов завершились успешно. Образ работает с read-only root filesystem и tmpfs для /tmp; на host открыт только loopback port. Base JRE закреплён digest. Эти результаты подтверждают локальный Docker runtime, а не Kubernetes rollout/resize. Доказательство — docs/evidence/phase-3-docker-smoke.json.

> [!exam]
> Почему проверять JAR отдельно от SpringBootTest? JAR проверяет packaging, main entry point, стартовые JVM flags, runtime properties и запуск из папки с кириллицей. Успешный test context не доказывает корректность собранного артефакта.
