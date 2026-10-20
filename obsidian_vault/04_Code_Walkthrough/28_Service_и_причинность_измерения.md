---
tags: [kubernetes, endpointslice, controller, attribution, recovery]
aliases: [ServiceRouteReader, Каким Pod досталась нагрузка]
status: verified-control-plane
created: 2026-10-21
---
# Service и причинность измерения

Связи: [[27_Замкнутый_контроллер_и_границы_пробы]], [[26_Журнал_решений_контроллера]], [[18_Runtime_Kubernetes_и_свежесть]], [[15_Окно_телеметрии_и_полнота]], [[00_Главная_Карта_Диплома]].

> [!theory]
> Нам недостаточно измерить p95 одного HTTP адреса и одновременно увидеть heap каких-то Pod. Нужно связать адрес с Service, Service — с его endpoints, а endpoints — с теми же Pod UID/IP, для которых собраны JVM/cgroup метрики. Иначе latency и ресурсы могут описывать разные приложения.

## Модель доказательства

Обозначим закреплённую идентичность Service как $S_0=(UID_S,H(spec_S))$, где $H$ — SHA-256 канонического JSON. Пусть $P_t$ — фактический cohort из RuntimeSnapshot, а $E_t$ — объединённое множество backend после удаления одинаковых дубликатов между slices:

$$E_t=\{(UID_p,IP_p,port)\mid p\in P_t,\ IP_p\text{ принадлежит обслуживаемому IP family}\}.$$

В точке проверки требуются неизменность $S_t=S_0$, ownership/selector/port invariants и совпадение множеств. Для окна требуем равенство двух проверенных RouteProof, включая resourceVersion всех slices. Это проверка по обеим границам, а не утверждение $\forall t$ о сетевом маршруте внутри окна.

```mermaid
sequenceDiagram
    participant C as Controller
    participant K as Kubernetes API
    participant L as HTTP load generator
    participant M as Prometheus
    C->>K: Actual ready Pod UID / IP / ports
    C->>K: Service UID/spec + все EndpointSlice
    C->>C: Точное объединение endpoints, API conditions
    C->>C: Fsync route_before
    C->>L: Новый warmup и measured traffic
    C->>K: Повтор actual snapshot и route proof
    C->>C: Fsync route_after и сравнение границ
    C->>M: Метрики того же cohort/JVM identity
    C->>C: Durable decision
    C->>K: Accept / rollback
    C->>K: Повтор route перед learning при accept
    C->>C: Tell/fail и terminal fsync
```

## Контракты ServiceRouteReader

> [!code]
> `src/optimizer-engine/jvm_optimizer/service_route.py` содержит ServiceRef, ServiceIdentity, Endpoint, RouteProof и concrete reader на том же KubernetesClient. Никакого fallback на приблизительный score здесь нет.

`ServiceRef` задаёт namespace, имя, HTTP порт, имя порта и cluster domain. Namespace должен совпасть с workload. Политика лаборатории поддерживает обычный ClusterIP с Cluster internal traffic, без ClientIP affinity и topology preference. Это параметры нашего контролируемого эксперимента, а не универсальное ограничение Kubernetes.

`_service` проверяет имя/namespace/kind/API, отсутствие удаления, routable ClusterIP и selector, нужный TCP port и разрешённый origin. Для прямой нагрузки hostname должен быть namespace-qualified Service DNS либо actual ClusterIP. Короткое произвольное имя или внешний URL не принимаются на веру. Путь URL ограничен корнем, embedded credentials запрещены.

`ServiceIdentity` закрепляет UID и полный spec digest. UID защищает от молчаливой замены Service с прежним именем; digest — от смены selector/портов/маршрутной политики в старой истории.

`_validate` сверяет selector с actual Pod labels. Named targetPort должен разрешиться в порт целевого контейнера. Далее собираются endpoints всех slices: проверяются Service owner UID/name, service-name и managed-by labels, IPv4/IPv6, backend port, Pod targetRef и actual IP. Дубликаты одной и той же записи удаляются множеством Endpoint. Разные Pod с одинаковым backend IP либо повторяющиеся Slice UID считаются неоднозначными.

Nullable conditions следуют контракту API, а не Python truthiness: отсутствующий/null ready и serving означают true, terminating — false. `1`, `0`, строки и другие типы не приводятся к boolean. Проверяются все три условия; terminating endpoint не допускается к измерению. Controller-managed endpoint должен содержать ровно один адрес: несколько addresses не выдаются за несколько реально маршрутизируемых backend.

`prove` читает Service до и после согласованного списка slices; оба чтения должны соответствовать pinned identity. Невалидный API payload преобразуется в ServiceRouteError. Временный неполный/устаревший cohort получает ServiceRouteTransition. Только для него `wait_ready` повторяет проверку с timeout/poll; произвольная ошибка авторизации или чужой Service не превращается в успешное пустое множество.

Первый live прогон обнаружил отличие настоящего wire payload от примера `kubectl get -o json`: TypeMeta (`kind`/`apiVersion`) находится на уровне EndpointSliceList, но у items опущен. Reader привязан к точному discovery.k8s.io/v1 URL, поэтому отсутствие item TypeMeta допустимо; противоречащие явно заданные поля отклоняются. Fixtures исправлены под настоящий wire format, а live FAIL43c9bdb6c9a9 сохранён. Это пример того, почему protocol fixtures недостаточны без реального API.

`RouteProof.verify_bracket` сравнивает identity, Slice name/UID/resourceVersion, endpoints и proxy flag. Даже совпадающие адреса при изменённом Slice resourceVersion инвалидируют окно. Это намеренно консервативная политика наблюдений.

## Почему proxy требует явного выбора

HTTP protocol tests используют реальные localhost servers вместо DNS настоящего кластера. Для них есть `allow_loopback_proxy`, включаемый явно и сохраняемый в binding/proof. Он допускает только literal loopback IP, не произвольный внешний домен. Без флага localhost отклоняется. Даже успешный proxy test не является direct-Service benchmark: port-forward или локальный proxy может вести лишь к одному backend.

## Восстановление при удалённом Service

Предположим, candidate уже применён, после чего Service удалили. Нельзя требовать успешного чтения исчезнувшего Service как предварительного условия отката ресурсов приложения: такой порядок удерживал бы плохую конфигурацию из-за отказа наблюдателя.

> [!code]
> `controller.py::_guard` проверяет Lease/VPA/Deployment/image/program binding для права изменять workload. Live Service proof выполняется отдельно перед proposal/нагрузкой, по границам окна и перед learning. Ошибка последнего proof отзывает pending accept через `TrialLedger.revoke`, затем matching actor возвращает safe_before.

Публичный descriptor окружения теперь записывается в ledger header schema3. `TrialLedger.read_binding` проверяет реальную hash-chain и lock, возвращая detached копию. После этого constructor повторно сверяет policy fingerprint. Reopen не должен сначала заново обнаруживать удалённый Service. Старый header без descriptor не подменяется новым автоматически.

Схема3 сохраняет applied cohort/restart counts и отдельное revoke из схемы2. Исходное measurement при safety veto не переписывается; валидное наблюдение может обучить модель, хотя candidate уже откатан. Это отличается от ошибки самого measurement window, когда числовое observation не создаётся.

## Что доказывает и чего не доказывает проверка

Проверяется актуальная конфигурация control plane и две границы окна. Не проверяются каждый пакет, непрерывная история создания/удаления дополнительных slices, dataplane kube-proxy или DNS resolver во время каждого запроса. Совпадение endpoints не означает равную долю запросов на каждом Pod: connection reuse и конкретная работа балансировщика могут дать неравномерное распределение. Для сравнений нужны одинаковая программа клиентов и сохранённые фактические метрики, а не обещание идеальной балансировки.

## Тесты и защита прав

`tests/integration/test_service_route_http.py` выполняет настоящие HTTP запросы. Проверяются multiple slices, dual stack, API defaults, чужие UID/owner/manager/IP/port, удаление Service, readiness convergence и RV change при одинаковых адресах.

`test_controller_http.py` добавляет удаление/пересоздание Service, смену selector и чужой endpoint после measurement. Проверяется rollback и сохранение валидного observation, а также reopen pending trial при отсутствующем Service.

Chart выдаёт optimizer только get собственного Service и get/list EndpointSlice своего namespace. List Services, чужой Service, Secrets и записи EndpointSlice остаются запрещены. `smoke_service_route.py` использует настоящий TLS/ServiceAccount, подтверждает actual cohort и удаляет временные credentials. Это read-only attribution proof; он не генерирует HTTP трафик через Service и не доказывает latency/throughput системы.

Live run `fa42fdca769d` PASS: exact Service UID/spec, два actual backend, стабильные Slice UID/RV, TLS и Forbidden для чужого Service/Secrets. Temporary token/CA удалены (`credentials_removed=true`). Helm revision4 и22clusterchecks PASS; отдельный before/after JSON подтвердил неизменные Deployment generation, Pod UID/imageID/restart counts при read-only RBAC update. In-cluster HTTP online E2E остаётся следующим этапом.

> [!exam]
> Почему недостаточно одного EndpointSlice? Полный backend набор может находиться в нескольких slices и разных IP families. Нужно объединить все относящиеся к Service записи и удалить одинаковые дубликаты, сохранив проверку ownership и actual UID/IP.

> [!exam]
> Зачем сохранять binding целиком, если уже есть hash? Hash проверяет совпадение, но не восстанавливает потерянный descriptor. Во время recovery Service может отсутствовать; публичное исходное описание должно быть доступно до обращения к нему.

Первичные источники: [EndpointSlice concepts](https://kubernetes.io/docs/concepts/services-networking/endpoint-slices/), [EndpointSlice API](https://kubernetes.io/docs/reference/kubernetes-api/discovery/endpoint-slice-v1/). Связь документации с нашим алгоритмом является архитектурным решением, а не гарантией Kubernetes для всего эксперимента.
