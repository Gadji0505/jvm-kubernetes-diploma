---
tags: [kubernetes, lease, concurrency, resize, safety, walkthrough]
aliases: [Безопасная запись Kubernetes]
status: live-primitives-verified
created: 2026-10-19
---
# Lease CAS и реальный resize

Связи: [[18_Runtime_Kubernetes_и_свежесть]], [[17_Helm_RBAC_и_наблюдаемость]], [[14_Процесс_JVM_и_испытание]], [[09_Журнал_и_восстановление]], [[05_Вопросы_защиты]].

> [!theory]
> Измерять систему и менять её — разные контракты. GET можно повторить после временного сбоя. PATCH после таймаута мог уже примениться: отсутствие ответа не доказывает отсутствие изменения. Нужен authoritative read-back и условная запись по версии объекта.

## Optimistic concurrency

UID отличает новый объект с прежним именем от старого. resourceVersion — непрозрачный идентификатор версии API, его нельзя интерпретировать как глобальный числовой счётчик. Клиент хранит строку и требует точного равенства прочитанной версии перед изменением.

```json
[
  {"op":"test","path":"/metadata/uid","value":"прочитанный UID"},
  {"op":"test","path":"/metadata/resourceVersion","value":"прочитанная версия"},
  {"op":"add","path":"/spec/containers/0/resources","value":{"requests":{"cpu":"600m","memory":"512Mi"},"limits":{"cpu":"1100m","memory":"1Gi"}}}
]
```

Пример показывает форму протокола, а не готовые значения для копирования на произвольный Pod. Индекс контейнера нужно вычислить по имени, UID и версию получить непосредственно перед операцией. Если другой writer или kubelet обновил объект, test может отклонить PATCH. Это конфликт, а не основание убрать проверку.

> [!code]
> `kubernetes.py:46` object_identity требует UID/resourceVersion. `conditional_changes:51` добавляет два test перед пользовательскими add/replace/remove и запрещает менять идентификационные metadata. `KubernetesClient.patch:233` использует application/json-patch+json. `_write:237` сериализует только конечный JSON, ограничивает размер, запрещает redirects и имеет ровно одну сетевую попытку. 5xx, transport timeout, повреждённый или чрезмерный ответ успешной записи дают KubernetesWriteUncertain. Неизвестный исход не превращается в успешный rollback или бесконечный retry.

POST Lease также не повторяется автоматически. При неопределённом создании контроллер читает Lease: совпадение уникального holder подтверждает результат, другой holder означает потерянную гонку. В HTTP-тесте сервер реально принимает POST, задерживает ответ дольше timeout и позволяет второму HTTP GET прочитать уже созданный объект.

## Что гарантирует Lease

Lease — Kubernetes-объект coordination.k8s.io/v1 с holderIdentity, leaseDurationSeconds, acquireTime, renewTime и leaseTransitions. Наш holder генерируется заново на каждый процесс контроллера. Второй кооперативный процесс не начинает изменения, пока блокировка занята.

```mermaid
stateDiagram-v2
    [*] --> Observing
    Observing --> Held: create или CAS после истечения наблюдаемого TTL
    Observing --> Busy: другой holder обновляет Lease
    Held --> Held: подтверждённый renew
    Held --> Lost: timeout renew или другой UID/holder
    Held --> Released: условный release
    Lost --> Observing: явное повторное acquire
    Released --> [*]
```

Нельзя сравнивать renewTime чужого узла с локальным wall clock и захватывать Lease только потому, что часы отличаются. Вместо этого клиент запоминает момент первого локального наблюдения неизменной записи и ждёт её duration плюс safety margin:

$$t_{takeover}\ge t_{observe}+D+S.$$

Изменение наблюдаемой записи сбрасывает отсчёт. Собственный срок разрешения операций считается консервативно от монотонного момента отправки подтверждённой записи, а не от получения ответа:

$$t_{local\_stop}=t_{send}+D-S.$$

Таким образом, задержка ответа не продлевает разрешение writer. Policy дополнительно требует, чтобы duration превышал сумму ограниченных API deadlines и запасов. По умолчанию D=60s, renew interval=10s, margin=5s. Математические соотношения описывают протокол при ограниченных задержках и кооперативных участниках, а не универсальную гарантию распределённого mutual exclusion.

> [!theory]
> Lease не является server-side fencing для отдельного Pod PATCH. Проверка Lease и изменение Pod — две операции над разными объектами. Произвольно надолго приостановленный процесс нельзя полностью обезвредить одной Lease. Поэтому необходимы ограниченные request deadlines, проверка ownership перед изменением, остановка при потере Lease и UID/resourceVersion CAS самого изменяемого объекта. Для строгого fencing при произвольных паузах понадобился бы дополнительный механизм admission/операторской сериализации. В дипломе нельзя приписывать Lease более сильную гарантию, чем реализовано.

## Разбор coordination.py

Строки соответствуют checkpoint с primitives; после развития модуля сверять символы и текущий исходник.

| Символ | Смысл |
|---|---|
| LeaseBusy, LeaseLost, CompetingController | Разделяют занятую блокировку, потерю разрешения и конкурирующее управление VPA |
| LeasePolicy | Проверяет положительность duration/interval/margin/poll и необходимый временной запас |
| KubernetesLease.__init__ | Проверяет namespace/name/holder, создаёт пути API, asyncio.Lock и локальные monotonic timestamps |
| _spec | Формирует новый lease record, время acquire/renew и transitions; не использует чужое время как доказательство expiry |
| _observe | Проверяет holder/duration/renewTime, запоминает содержимое spec и отсчитывает локальный TTL |
| _confirm | Требует свой holder и ожидаемый duration в ответе, сохраняет UID и срок локального разрешения |
| acquire | Обрабатывает 404/create, неопределённый POST/read-back, гонку 409, свободный Lease и takeover по CAS; caller задаёт ограничение ожидания |
| check_local | Синхронно запрещает работу при потере ownership или приближении deadline |
| renew | Читает текущий Lease, проверяет UID/holder, повторно проверяет срок и выполняет условный PATCH; при неизвестном результате запрещает mutation |
| ensure_held | Обновляет Lease через настоящий API непосредственно перед операцией и проверяет локальный срок |
| release | Сначала снимает локальное разрешение; очищает holder только при совпадении актуального UID/holder; чужую Lease не освобождает |
| _heartbeat | Фоновое bounded renewal; сетевой/data сбой сохраняет причину и запрещает последующие операции |
| __aenter__/__aexit__ | Владеют heartbeat task; перед release отменяют и дожидаются её окончания |
| check_capabilities | Проверяет discovery pods/resize, явно различает VPA API 404 и ошибки доступа/связи |

## VPA interlock и capability

Успешный Kubernetes version output не доказывает доступность resize API. Проверяется discovery resource pods/resize, namespaced=true и verb patch. Отсутствие capability должен обработать будущий актуатор как явно зарегистрированный rollout fallback.

Для VPA GET discovery 404 означает отсутствие конкретного API. 403 или timeout не означают отсутствие VPA. Если API доступен, читаются VPA namespace. В нашем выделенном namespace политика консервативна: любой updateMode, кроме Off, запрещает собственные изменения ресурсов, включая Initial и неизвестные режимы. Так охватываются также VPA, направленные на Pod/ReplicaSet. Это namespace-wide исследовательская политика, а не обещание корректного совмещения произвольных контроллеров в общем production namespace.

Live VPA baseline ещё не установлен. Проверки Active/Off/default/forbidden выполнены настоящими HTTP-клиентами на protocol fixture; реальный кластер подтвердил vpa_api=false. Это разные уровни доказательств.

## Настоящий CPU resize и возврат

`scripts/smoke_kubernetes_writes.py` подключается напрямую по HTTPS к API кластера. CA получена из локального kubeconfig, краткоживущий токен — для ServiceAccount jvm-optimizer. API-клиент не получает административный ключ. Токен атомарно заменяется новым между запросами; следующие чтения используют обновлённый файл. Запрос Secrets возвращает 403.

Внутри Lease второй holder получает LeaseBusy. После fsynced записи smoke intent целевой контейнер одного Pod изменяется через pods/resize. Проверяются неизменные Pod/container/JVM identity, restart count и heap, а также отсутствие активных resize conditions и точное совпадение status.containerStatuses.resources с желаемым значением. Старый resourceVersion затем намеренно отправляется снова: API отклоняет запрос. finally выполняет условный возврат исходных ресурсов и повторно ждёт подтверждённого состояния.

Первый run 4e7662c8ae83 застал изменение applied resources между двумя чтениями snapshot и завершился FAIL. Снимок правильно не объявил переходное состояние стабильным. Отдельная проверка API подтвердила возврат исходных ресурсов и пустой holder Lease. Введён KubernetesTransition: polling при resize может повторить наблюдение вне измерительного окна, но collector не принимает такое окно как стабильное.

Run 370e1385bbd0 прошёл status-based проверку. Финальный run 4950f2765e0a дополнительно проверил ядро:

| Показатель | До | После resize | После возврата |
|---|---:|---:|---:|
| CPU request | 500m | 600m | 500m |
| CPU limit | 1000m | 1100m | 1000m |
| cpu.max quota/period, μs | 100000/100000 | 110000/100000 | 100000/100000 |
| cpu.weight | 59 | 67 | 59 |
| Runtime.availableProcessors | 1 | 2 | 1 |
| Target restart count | 0 | 0 | 0 |

cpu.weight зависит от реализации преобразования requests в относительный вес. В verifier не зашито универсальное ожидаемое число: проверяются рост веса и точный возврат исходного. Quota соответствует limit через $C_{lim}=1000\cdot quota/period$ в millicores. Память, heap и идентичность процесса не менялись. Обнаруженное изменение availableProcessors не доказывает адаптацию всех JVM ergonomics или числа GC workers.

Чтение /sys/fs/cgroup/cpu.max и cpu.weight выполняет независимый observer через локальный операторский контекст kubectl exec. Управляющему ServiceAccount право pods/exec не выдавалось. Токены и CA-файлы после проверки удалены, в evidence их содержимого нет.

> [!exam]
> Успешный resize verifier — это уже готовый online актуатор? Нет. Он проверил API primitives и обратимый одиночный переход. Production actuator должен управлять всем cohort, durable Deployment intent по ADR0003, восстановлением после crash, частичным apply, QoS/native reserve, rollout JVM flags и reconciliation новых Pod. Локальный smoke journal и finally не заменяют эти функции.

> [!exam]
> Почему после resize не сравнивается весь PodRuntime побитово с исходным? CPU ресурсы намеренно изменились, а availableProcessors может законно обновиться. Проверяются invariants identity/restarts/heap и ожидаемые новые resources; это отличается от неизменности runtime внутри измерительного окна.

Suite: 80 unit + 38 loopback HTTP integration tests и strict Pyright 0 errors. Последние 11 HTTP tests отдельно покрывают CAS, неопределённый write, concurrent acquisition, renew/release, takeover без доверия wall clock, потерю lease и VPA interlock.

Источники: [Lease API](https://kubernetes.io/docs/reference/kubernetes-api/coordination/lease-v1/), [In-place resize](https://kubernetes.io/docs/tasks/configure-pod-container/resize-container-resources/), [VPA API types](https://github.com/kubernetes/autoscaler/blob/master/vertical-pod-autoscaler/pkg/apis/autoscaling.k8s.io/v1/types.go).
