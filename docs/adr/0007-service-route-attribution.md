# ADR 0007: явная атрибуция HTTP маршрута измеряемому cohort

Дата: 2026-10-21. Статус: HTTP protocol tests и live read-only ServiceAccount proof fa42fdca769d PASS; in-cluster traffic E2E ещё открыт.

Сохранённый service URL не доказывает, что запросы направлены в измеряемые Pod. Контроллер принимает обязательный ServiceRef. История закрепляет Service UID и SHA-256 полного spec. Перед proposal и после actuation проверяется готовность всех EndpointSlice выбранного Service, ownership, managed-by, targetRef Pod UID, actual Pod IP, named container port и точное объединённое множество endpoints. Дубликаты одинаковых endpoints между slices сворачиваются; IPv4/IPv6 должны полностью покрывать реальные IP обслуживаемых семейств. Endpoint с несколькими addresses отклоняется: kube-proxy не считает их независимыми backend.

Nullable conditions используют значения API: ready/serving=true, terminating=false. Не булевы значения отклоняются. Отсутствующее поле не объявляется неизвестной готовностью вопреки контракту Kubernetes. Неполный либо устаревший cohort допускает только ограниченное ожидание convergence, без запуска measured traffic.

Два RouteProof вокруг warmup/measure должны совпасть по Service identity, endpoints и Slice name/UID/resourceVersion. Изменение инвалидирует пробу. Это bracket-проверка control plane; она не является непрерывным watch, packet trace, проверкой kube-proxy dataplane или доказательством равномерного распределения запросов. Предварительный proof сохраняется до нагрузки, чтобы отказ Prometheus не удалял provenance уже начатой пробы.

Для production-сценария допустим canonical namespace-qualified Service DNS либо его реальный ClusterIP и порт. Loopback proxy требует явного opt-in и фиксируется в binding/proof; он пригоден для HTTP protocol fixtures и не выдаётся за оценку Service latency. В лаборатории поддерживается ClusterIP/Cluster internal traffic без affinity и topology preference.

Проверки, разрешающие изменение/восстановление workload, отделены от mutable traffic route. Если Service исчез после изменения ресурсов, это не должно запрещать workload rollback. Перед learning неподтверждённый маршрут отзывает ещё не разрешённый моделью accept через отдельное durable revoke. Реальное measurement остаётся в audit/model, а actual candidate возвращается к safe_before.

Ledger schema3 сохраняет публичный environment descriptor в header вместе с policy fingerprint. `read_binding` проверяет hash-chain и берёт файловый lock; затем нормальный constructor вновь проверяет policy. Reopen не должен сначала заново открывать удалённый Service. Схемы без descriptor требуют явной миграции, не автоматической подмены binding.

RBAC: get только Service целевого release; get/list EndpointSlice только выделенного namespace. Списка Services, записи Service/EndpointSlice, доступа к чужому Service или Secrets optimizer не получает. Проверяются настоящим authorizer и отдельным TLS/SA read-only verifier.

Первичные источники: [EndpointSlice concepts](https://kubernetes.io/docs/concepts/services-networking/endpoint-slices/), [discovery.k8s.io/v1 API](https://kubernetes.io/docs/reference/kubernetes-api/discovery/endpoint-slice-v1/).

Live-коррекция: typed list items в настоящем wire JSON не содержат TypeMeta, хотя kubectl printer добавляет их. Reader допускает omitted kind/apiVersion для items, поскольку GVR закреплён запросом; явно противоречащие значения отклоняет. Исходный FAIL сохранён, fixtures приведены к wire shape. Проверки owner/UID/selector/port/cohort не ослаблялись. Helm revision4/22clusterchecks подтвердили narrow RBAC и отсутствие workload restart.
