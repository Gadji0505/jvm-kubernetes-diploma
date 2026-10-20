# VPA на собственном исследовательском стенде

Официальные исходники VPA1.7.1 и Metrics Server0.8.1 сохранены в `upstream` без редактирования. `sources.lock.json` содержит URL, SHA-256 файлов и проверенные digest image index. Генератор проверяет каждый файл до разбора YAML. Он не скачивает незакреплённую ветку при установке. Python-инструменты используют зависимости `requirements-tools.txt`; основной optimizer не зависит от YAML/cryptography.

Из корня проекта, с Python3.12+ и установленными tools dependencies:

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
python -m pip install --target './.tools/python' -r './infra/k8s/vpa/requirements-tools.txt'
python './scripts/configure_kubelet_serving_tls.py'
python './scripts/install_vpa.py'
```

Обе команды проверяют Docker ownership label трёх узлов `jvm-opt` и фактический список узлов через project kubeconfig/context. Другие кластеры не изменяются. TLS bootstrap меняет собственный kubelet ConfigMap и три node config, перезапускает kubelet, затем проверяет CSR: requester/groups, signer, подпись, subject, RSA/ECDSA usages, SAN DNS/IP против актуального Node. CSR с посторонними SAN не одобряется. После перезапуска Docker адреса узлов могут измениться: необходимо снова проверить/одобрить новые запросы. Удаление старых сертификатов и отключение TLS не используются.

Установка размещает контроллеры и Metrics Server в `vpa-system`; VPA ClusterRole/Binding имеют префикс `jvm-opt-`. Namespace-scoped authentication-reader RoleBinding Metrics Server намеренно находится в `kube-system`, где расположен upstream Role. APIService общекластерный. Контроллеры VPA ищут VPA-объекты только в `jvm-opt`. Это отдельный исследовательский режим, не обещание полной изоляции RBAC стороннего upstream контроллера.

Каждый компонент имеет requests25m/64Mi и limits300m/256Mi. Это ограничение малого стенда, не рекомендация для production или доказательство достаточности на большом кластере. Превышение лимита должно оставаться видимым как отказ, а не скрываться увеличением лимитов во время сравнения методов.

TLS private keys создаются в памяти и отправляются в Secret через stdin; локальные JSON/evidence их не содержат. Существующие Secret переиспользуются после проверки подписи, соответствия private key, SAN и срока. Установщик не выполняет неявную ротацию. Серверные сертификаты действуют90дней; обновление перед истечением — отдельная операция. Aggregator проверяет CA Metrics Server, сам Metrics Server проверяет CA и адрес kubelet; `insecureSkipTLSVerify` и `--kubelet-insecure-tls` не используются.

Readiness требует observedGeneration и фактические replicas/updated/ready/available. Старое ProgressDeadlineExceeded после остановки Docker не считается доказательством текущего отказа; ожидание ограничено180s. Установщик подтверждает доступность Metrics API и наличие данных всех трёх узлов.

`baseline-off.yaml` задаёт только наблюдение. Контролируются container CPU/memory requests, limits остаются фиксированными. Memory min640Mi оставляет явное ограничение над heap512Mi, но фактическую защиту процесса задаёт memory limit1024Mi. Эти параметры функционального теста не являются оптимальной конфигурацией. Режим `Off` не доказывает работу updater. Для baseline необходимо отдельно проверить `Recreate` или `InPlaceOrRecreate` на новых фактических Pod resources, запрет конкуренции с optimizer и восстановление исходной конфигурации.

Остановка VPA не возвращает ресурсы существующих подов. Завершение baseline требует проверяемого maintenance rollout исходного template с новым Pod/JVM identity и корректного архивирования прежних intents, связанных с прежним spec hash. Такой reset учитывать отдельно от оптимизационных испытаний.

Источники: [VPA installation1.7.1](https://github.com/kubernetes/autoscaler/blob/vertical-pod-autoscaler-1.7.1/vertical-pod-autoscaler/docs/installation.md), [API modes](https://github.com/kubernetes/autoscaler/blob/vertical-pod-autoscaler-1.7.1/vertical-pod-autoscaler/docs/api.md), [signed kubelet serving certificates](https://kubernetes.io/docs/tasks/administer-cluster/kubeadm/kubeadm-certs/#enabling-signed-kubelet-serving-certificates).

## Проверка приложения

`python ./scripts/smoke_vpa.py` выполняет первый функциональный run при отсутствии jvm-target-baseline. Создаёт Off VPA, получает рекомендацию, включает Recreate, проверяет отказ обоих собственных actuators и actual applied resources всех replacement Pods. В finally возвращает Off, архивирует прежние completed intents в fsynced journal и делает UID/RV/spec-conditional maintenance rollout исходных ресурсов. Исходные heap/limits/env/image/replicas/strategy сохраняются; template получает только новый reset annotation. Тест оставляет свой VPA в Off и отказывается повторно захватывать существующий VPA без явного recovery/review. Для сравнительных повторов потребуется отдельный benchmark lifecycle manager.

Run462add50d8ba terminal PASS: baseline500m/512Mi requests → VPA100m/640Mi → baseline500m/512Mi; limits1000m/1024Mi и heap128/512Mi сохранены. Raw journal, events, updater logs и JSON находятся в docs/evidence/phase-5-vpa-*. Это idle functional proof, не оценка SLO/экономии.

После Docker restart IP nodes могут измениться. `configure_kubelet_serving_tls.py` проверяет новые bound CSR и ждёт публичные installed certificates с подписью cluster CA, корректными subject/EKU/validity и SAN текущих IP. Старый symlink не считается готовностью. Private-key часть kubelet PEM не выводится. После этого отдельно проверять свежие данные всех node в `/apis/metrics.k8s.io/v1beta1/nodes`: установку файла нельзя выдавать за уже успешное TLS scraping. Восстановление20окт: `docs/evidence/phase-6-cluster-restored.json`.
