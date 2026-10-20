---
tags: [kubernetes, telemetry, runtime, security, walkthrough]
aliases: [Снимок реального состояния]
status: live-read-verified
created: 2026-10-19
---
# Runtime Kubernetes и свежесть

Связи: [[14_Процесс_JVM_и_испытание]], [[15_Окно_телеметрии_и_полнота]], [[17_Helm_RBAC_и_наблюдаемость]], [[09_Журнал_и_восстановление]], [[05_Вопросы_защиты]].

> [!theory]
> Метрика без доказательства того, какому процессу она принадлежит, не является наблюдением конкретного эксперимента. Имя Pod может быть недостаточно: контроллер создаёт новые экземпляры, а контейнер внутри прежнего Pod может перезапуститься. Нужны UID Pod, runtime containerID и UUID процесса JVM.

```mermaid
sequenceDiagram
    participant R as RuntimeReader
    participant K as Kubernetes API
    participant J as JVM configuration
    participant L as Load generator
    participant P as Prometheus
    R->>K: Deployment Ready, ReplicaSet owners, Pod cohort
    R->>J: JVM run ID and heap configuration per Pod
    R->>K: Re-read cohort and container state
    R->>L: Verified before snapshot
    L->>J: Warmup and measured traffic
    R->>K: Read after snapshot and validate ownership
    R->>J: Same JVM process and settings
    R->>P: Historical CPU, memory, heap, CFS and GC window
    P-->>R: Values plus original source ages
    R->>R: Accept data only if attribution and freshness hold
```

## Разбор модуля kubernetes.py

Пути относительно корня проекта; номера строк относятся к реализации readonly checkpoint, уточнять по текущему исходнику после следующих изменений.

> [!code]
> `src/optimizer-engine/jvm_optimizer/kubernetes.py`, строки 24–53: отдельные transport/status/data ошибки и валидаторы JSON. `bool` не принимается за целый restartCount, хотя в Python bool наследует int. Отсутствующее поле вызывает исключение; оно не становится нулём.

Строки 56–76: quantity переводит десятичную строку в Decimal, отделяет SI/binary/exponent suffix, переводит CPU в millicores, память в bytes. Проверяет, что результат положительный, целый и ограничен int64. Это контракт дискретной системы: произвольная дробь байта или millicore отвергается, а не округляется скрыто. Например, 0.5 CPU = 500m, 1Gi = 1073741824 bytes, 1G = 1000000000 bytes.

Строки 80–95: ContainerResources хранит все четыре request/limit. `parse` требует реальные requests/limits из API, проверяет порядок. Не заменяет request фактическим usage и не подставляет desired spec вместо status.

Строки 98–112: KubernetesOptions задаёт отдельные request/total timeout, ограничение попыток, размера ответа и страниц. `ceil_threshold=inf` предотвращает округление коротких aiohttp timeout до целой секунды.

Строки 115–145: URL допускает HTTPS с системной/заданной CA. Встроенные credentials, query, fragment и префикс path запрещены. HTTP разрешён только явно для числового loopback и без bearer token. TLS validation не выключается. Async context владеет ClientSession и закрывает connector.

Строки 147–189: GET проверяет путь, создаёт общий deadline для retries, читает projected token заново на каждую попытку для поддержки rotation, запрещает redirects. Повторяются transport/transient 429/5xx; 403 и остальные постоянные статусы завершаются немедленно. Тело ошибки сервера не включается в сообщение: там могут быть приватные данные. Успешный JSON читается с byte limit и должен быть object.

Строки 191–215: list использует limit/continue. Все страницы должны сохранять resourceVersion. Повторный continuation, изменившаяся версия, истечение токена или превышение max_pages аннулируют список. Частичный результат не возвращается как полный cohort.

Строки 219–233: WorkloadRef задаёт namespace, именованный Deployment, container, selector и порт. Selector не заменяет проверку ownerReferences — он лишь ограничивает запрос.

Строки 237–273: PodRuntime включает desired resources из spec и applied resources из containerStatuses.resources. Отсутствие status.resources выражено None: это неизвестное состояние, а не равенство spec. Raw Pod/config сохранены для аудита, но не сравниваются целиком: Kubernetes может обновить несущественные timestamps. RuntimeSnapshot хранит границы своего чтения, Deployment UID/generation и упорядоченные PodRuntime.

`window_to` требует одинаковый Deployment, поколение, pod/container/JVM identity и runtime configuration. Restart count должен оставаться тем же. При любом различии окно отвергается. Это подтверждает отсутствие перезапуска основной JVM, но НЕ отсутствие OOM kills дочерних процессов. Прежний вывод OOM0 по этим признакам был неполным; физическое опровержение и новый kernel sensor описаны в [[32_OOM_без_рестарта_JVM]]. Java sensor проверен реальным fault; Python integration реализована следующим шагом, см. [[33_Счётчики_OOM_и_durable_safety]]. Исторические raw reports не переписываются и не выдаются за более сильное доказательство.

Строки 277–282: `_controller_uid` требует единственного controller owner нужного kind. Простого наличия label приложения недостаточно.

Строки 289–308: `_cohort` читает разрешённый Deployment, проверяет observedGeneration и полную rollout readiness. Затем находит ReplicaSet с owner UID именно этого Deployment и требует, чтобы все выбранные Pod принадлежали этим ReplicaSet. Число Pod должно совпасть с replicas; старые terminating Pod также делают cohort неподходящим.

Строки 310–338: `_pod` требует свой namespace и ownership label, отсутствие deletionTimestamp, Ready/Running Pod и целевой контейнер. Читает обязательный restartCount, lastState, containerID, heap из реального `/configuration`, applied resources целевого контейнера, node и QoS. Поле status.resources всего Pod не используется как подмена ресурсов контейнера.

Строки 340–344: proxy path строится только для проверенного Pod name и фиксированного endpoint, порт берётся из WorkloadRef. Строки 346–360: snapshot читает cohort до и после запросов JVM configuration и сравнивает существенное состояние. Это обнаруживает рестарт или rollout в процессе самого наблюдения. Атомарной транзакции между JVM и Kubernetes нет; дополнительные before/after проверки ограничивают гонки, а смена во время испытания проверяется вторым snapshot.

## Почему scrape interval не равен частоте наблюдения

Пусть $t_q$ — время оценки PromQL, $t_s$ — timestamp последнего исходного показателя cAdvisor. Тогда возраст:

$$A(t_q)=t_q-t_s.$$

Prometheus может scrape endpoint каждые 5 секунд и получать тот же старый cAdvisor sample. Если выключить honorTimestamps, ряд будет выглядеть свежим по времени scrape, хотя source observation старее. Поэтому используются исходные timestamps и запрос time() - timestamp(metric).

Первый live run 89ba4bad443f: 800/800 requests, но 5/9 complete steps и coverage=0.5556. Источник обновлялся реже scrape; видны возраста до 18.970s при пороге 15s. Проверка отклонила окно.

Исправление: `scripts/configure_kubelet_metrics.ps1` проверяет Docker ownership label трёх своих kind nodes и создаёт собственный systemd drop-in с --housekeeping-interval=2s. Он сохраняет все исходные kubelet argument groups. Проверяется реальная command line нового процесса; контейнеры приложения при этом не перезапускаются. Скрипт включён в create_cluster.ps1 для воспроизводимости.

Второй run b6ecb83a8281 не прошёл по transport timeout: kubelet restart оборвал прежние port-forward. Их terminal status подтверждён. Новый `scripts/run_kubernetes_smoke.py` создаёт собственные loopback forwards, проверяет readiness перед нагрузкой и завершает только собственные дочерние процессы через ExitStack. API proxy impersonates ограниченный optimizer service account, включая новый readonly ReplicaSet RBAC.

Третий run 673536adb619 PASS: 35s warmup, 40s measured window, 800/800 measured requests, 9/9 complete steps, max source age=5.125s, неизменный cohort и runtime. Warmup превышает CPU trailing-rate window 30s. GC p99=2.09049ms вычислен из настоящих histogram buckets; CPU mean=0.053825 cores, working-set peak суммарного cohort=518.945MiB, heap peak=143.631MiB.

Эти числа характеризуют функциональную проверку. kubectl service port-forward выбирает один backend; полученная HTTP latency включает этот транспорт. Нельзя выдавать её за прямую Service latency, производительность всего кластера или доказательство превосходства алгоритма. Для сравнительных экспериментов нужен генератор, обращающийся к Service напрямую из соответствующей среды.

## Проверки

Полный suite: 80 unit и 27 loopback HTTP integration tests, strict Pyright 0 errors. В 11 новых HTTP tests проверены owner chain, missing restartCount, restart during snapshot, changed heap/resources, unknown applied resources, pagination, forbidden/redirect without retry, retries/deadline/body limits, quantities и жизненный цикл.

> [!exam]
> Почему не увеличить допустимый age после первого провала? Порог должен следовать измерительной задаче. Здесь инфраструктура могла обеспечить нужную частоту, поэтому исправлен источник. На иной инфраструктуре порог и длительность окна можно пересмотреть заранее и обосновать, но не скрытно подгонять их под желаемый успешный результат.

> [!exam]
> Достаточно ли успеха этого теста для готовности online системы? Нет. Он проверяет readonly attribution/measurement. Mutation, capability detection, actual resize, rollback, Lease, VPA interlock, восстановление и сравнительные эксперименты остаются отдельными обязательными проверками. ADR0003 фиксирует план, но не подменяет реализацию.

Источники: [Kubernetes API concepts](https://kubernetes.io/docs/reference/using-api/api-concepts/), [In-place resize и status ресурсов](https://kubernetes.io/docs/tasks/configure-pod-container/resize-container-resources/), [cAdvisor housekeeping](https://github.com/google/cadvisor/blob/master/docs/runtime_options.md).
