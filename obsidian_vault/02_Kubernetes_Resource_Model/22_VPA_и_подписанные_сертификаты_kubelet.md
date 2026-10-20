---
tags: [kubernetes, vpa, tls, baseline, code]
aliases: [VPA baseline и TLS]
status: live-baseline-verified
created: 2026-10-19
---

# VPA и подписанные сертификаты kubelet

Связи: [[02_Ресурсы_Kubernetes]], [[17_Helm_RBAC_и_наблюдаемость]], [[19_Lease_CAS_и_реальный_resize]], [[21_Rollout_JVM_и_закрепление_ресурсов]], [[15_Окно_телеметрии_и_полнота]].

> [!theory]
> VPA рекомендует container requests по истории потребления. Recommender вычисляет рекомендацию, updater решает, нужно ли менять работающие поды, admission controller изменяет ресурсы при admission. Наличие рекомендации ещё не означает, что pod получил её. Режим Off нужен для наблюдения. Initial применяется при создании, Recreate может инициировать eviction, InPlaceOrRecreate пытается resize и допускает пересоздание. Auto в API1.7.1 устарел; режим baseline задаём явно. Число реплик фиксировано отдельно.

```mermaid
flowchart LR
    K[kubelet resource metrics] -->|TLS и cluster CA| M[Metrics Server]
    M -->|CA проверяется aggregator| A[Metrics API]
    A --> R[VPA recommender]
    R --> S[VPA status recommendation]
    S --> U[Updater]
    U --> P[Pod resize или eviction]
    S --> W[Admission webhook]
    W --> N[Новый Pod с ресурсами]
    O[Наш optimizer] --> G{VPA Off?}
    G -->|да и Lease held| T[Собственный actuator]
    G -->|нет| B[Запрет mutation]
```

Рекомендуемая память процесса не равна Xmx. Для исследования сохраняется ограничение

$$X_{mx}+H\le M_{limit},\qquad M_{request}\le M_{limit}.$$

VPA RequestsOnly меняет request, не Xmx и не limit. RequestsAndLimits дополнительно масштабирует limits пропорционально requests. При уменьшении памяти последнее может нарушить запас native memory; нельзя разрешать это без явной policy. В функциональном baseline heap512Mi, limit1024Mi и requests в640–768Mi — безопасная область выбранного теста, не научно доказанный optimum.

## Проверяемая идентичность сертификата

> [!theory]
> TLS одновременно проверяет доверенную подпись и соответствие адреса серверу. Сертификат правильного CA с IP старого узла всё равно непригоден для нового IP. После перезапуска Docker control-plane и worker поменяли адреса; Metrics Server отверг их, сохранив данные третьего узла. Это реальная проверка ошибки атрибуции адреса, а не отказ, который следует маскировать insecure TLS.

CSR — запрос на подпись публичного ключа; приватный ключ остаётся на узле. Одобрение разрешает cluster signer выпустить сертификат. Проверять только CommonName недостаточно: злоумышленный запрос может содержать чужие SAN. В нашем стенде одобрение требует:

1. Docker label доказывает принадлежность узла кластеру jvm-opt.
2. requester равен system:node:NAME, groups ограничены system:nodes/authenticated.
3. signer равен kubernetes.io/kubelet-serving.
4. CSR подпись действительна, subject содержит ожидаемые O/CN.
5. SAN DNS/IP входят в актуальные Node.status.addresses; лишние типы/адреса запрещены.
6. Для RSA разрешены digital signature/key encipherment/server auth; для ECDSA — digital signature/server auth. client auth запрещён.

## Привязка к коду

> [!code]
> `scripts/vpa_environment.py::upstream` сверяет SHA перед YAML; `render` меняет только явно описанные инфраструктурные поля, namespace/role references/images/resources/TLS. `owned_cluster` связывает Docker и Kubernetes inventories. `deployment_ready` проверяет observed generation и все фактические counters; отсутствие available не превращает его в успешный ноль.

`configure_kubelet_serving_tls.py::validate_csr` реализует проверки выше. `main` меняет ConfigMap и config собственных узлов, затем одобряет точный CSR UID/resourceVersion через approval subresource. Замена CSR между чтением и записью не должна пройти API CAS. Повторный запуск нужен при изменении адресов; произвольное автоматическое одобрение всех CSR запрещено.

`install_vpa.py::certificate_secret` создаёт RSA CA и leaf, SAN service.namespace.svc, проверяет уже существующие материалы. Key/Secret не попадают в evidence. CA leaf живёт90дней, затем нужна явная ротация. `main` проверяет symlink serving certificate, устанавливает ресурсы и требует Metrics API data всех узлов. Только последний тест подтверждает, что сертификаты действительно используются при scraping.

`tests/unit/test_vpa_infrastructure.py` строит настоящие RSA/ECDSA CSR и отвергает неверные subject/SAN/requester/groups/usages. Используется реальная криптография. Rendering тест читает настоящие vendored YAML, проверяет role links, pinned images и отсутствие insecure TLS.

## Функциональное подтверждение

Run462add50d8ba PASS: Off выдал настоящую рекомендацию100m/640Mi без изменения runtime; Recreate заблокировал оба собственных актора, VPA Updater создал EvictedByVPA, admission записал vpaUpdates на новых Pod. Оба Pod получили фактические requests100m/640Mi с прежними limits1000m/1024Mi и heap128/512Mi. После Off conditional maintenance rollout вернул requests500m/512Mi, новые Pod/JVM identities и restart0. Полный suite92unit+60HTTP, strict types0. Evidence: docs/evidence/phase-5-vpa-live-462add50d8ba.json, hashchain journal, финальные события/updater logs. Availability samples отражают Deployment status, а не HTTP availability. Это функциональная проверка на idle target, не доказательство эффективности алгоритма и не сравнительный эксперимент. Off после применения не восстанавливает старые pod requests. Для reset нужен maintenance rollout и архивирование прежних intents, иначе их spec fingerprint больше не соответствует новому template.

> [!exam]
> Почему одного скриншота VPA recommendation недостаточно? Потому что он показывает решение recommender, а не успешное применение updater/admission, фактическое выделение ресурсов kubelet и сохранение SLO приложения. У каждого утверждения требуется свой источник evidence.

Источники: [VPA API1.7.1](https://github.com/kubernetes/autoscaler/blob/vertical-pod-autoscaler-1.7.1/vertical-pod-autoscaler/docs/api.md), [VPA installation](https://github.com/kubernetes/autoscaler/blob/vertical-pod-autoscaler-1.7.1/vertical-pod-autoscaler/docs/installation.md), [Kubernetes kubelet TLS](https://kubernetes.io/docs/tasks/administer-cluster/kubeadm/kubeadm-certs/#enabling-signed-kubelet-serving-certificates).

`smoke_vpa.py::reset_patch` требует тот же Deployment UID, неизменный spec и прежние intent annotations; UID/RV tests атомарно защищают PATCH. Прежние intents сначала записываются в fsynced journal, затем убираются вместе со сменой template. Посторонние env/replicas/image/strategy сохраняются. Три независимых reset tests проверяют сохранение полей и отказ при внешнем UID/spec/intent. После теста известный VPA оставлен Off; повторный verifier намеренно отказывается молча захватывать существующий объект.

## Проверка реально установленного сертификата после перезапуска Docker

20 октября Docker был остановлен, после запуска существующий kind сохранился, но IP узлов поменялись. Kubelet создали новые serving CSR. Их одобрение прошло проверки identity/подписи/SAN, однако Metrics Server некоторое время продолжал видеть старые сертификаты: выпуск, сохранение файла и переключение TLS-сервера происходят асинхронно.

> [!theory]
> Наличие symlink `kubelet-server-current.pem` доказывает только наличие ссылки. Она могла существовать до смены IP. Даже Approved,Issued у CSR не доказывает, что kubelet уже обслуживает клиентов новым сертификатом.

> [!code]
> `configure_kubelet_serving_tls.py::verify_installed_certificate` проверяет подпись сертификата публичным ключом собственного cluster CA, сроки leaf/CA, точный subject system:node, serverAuth EKU и SAN для текущих InternalIP. CA leaf запрещён. Публичная PEM-часть извлекается через sed; private key из объединённого kubelet PEM не читается в вывод команды. Проверка возвращает fingerprint, DNS/IP и not_after для audit.

Цикл ожидания теперь завершается только после проверки actual installed certificates всех трёх узлов. Затем отдельно проверяется живой Metrics API: он подтверждает, что TLS-сервер kubelet, Metrics Server и aggregator действительно взаимодействуют. Это два разных evidence, и одно не заменяет другое.

`test_vpa_infrastructure.py` создаёт настоящие EC CA/leaf и проверяет корректный сертификат, старый IP, чужой node subject, истёкший срок, CA leaf, client-only EKU и чужую подпись. InvalidSignature преобразуется в явную ValueError с причиной; криптографический отказ не считается готовностью.

Live `docs/evidence/phase-6-cluster-restored.json` подтвердил свежие метрики всех трёх узлов, семь Ready deployments и heap128/512Mi обоих целевых Pod. После Docker restart у них по одному restart; прежние restart0 относятся к историческому run. TLS insecure flags не добавлялись.

> [!exam]
> Почему после выпуска нового сертификата старые TLS ошибки могут остаться в tail логов? Логи содержат исторические попытки. Текущую готовность подтверждают новые успешные данные с допустимым возрастом и актуальное состояние сервиса; отсутствие старых сообщений не является критерием восстановления.
