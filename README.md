# Интеллектуальная оптимизация JVM и Kubernetes

Исследовательская система online Bayesian Optimization и гибридного поиска конфигураций JVM и контейнерных ресурсов. Разработка ведётся по полному заданию в `docs/assignment.txt`.

Текущее состояние и точное действие для продолжения: [STATE.md](STATE.md). Полный план: [ROADMAP.md](ROADMAP.md). Проверяемый контракт: [requirements.md](docs/requirements.md).

## Воспроизводимость

Все команды ниже выполняются из корня проекта в PowerShell. Пути с пробелами и кириллицей всегда заключаются в кавычки.

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
python -m unittest discover -s "tests/unit" -v
```

Для Python требуется 3.12+ и NumPy; зависимости зафиксированы в `pyproject.toml`. Java-сервис требует JDK 21 и Maven. Контейнерные проверки требуют работающего Docker Engine; кластерные проверки — изолированного Kubernetes-кластера. Прохождение unit-тестов не подтверждает работу в Kubernetes.

Последний полный Python suite: 98 unit + 60 HTTP integration tests, strict Pyright без ошибок; Java target-service — 19 JUnit/HTTP/OTLP tests. Проверка готового JAR: `python 'scripts/smoke_java.py'`. Инструкция сервиса: [src/target-service/README.md](src/target-service/README.md). Для запуска общего Python suite можно использовать `scripts/test.ps1 -PythonExecutable '<путь к Python>'`; флаг `-TypeCheck` включает strict Pyright. Внешние protocol fixtures проверяют HTTP-контракты; настоящие Kubernetes-проверки выполняются отдельно.

## Живые проверки на собственном стенде

Установленный кластер `jvm-opt` использует только `artifacts/runtime/kubeconfig-kind.yaml` и context `kind-jvm-opt`. Образы и версии закреплены в infra. `scripts/create_cluster.ps1` проверяет существующий кластер и настраивает частоту cAdvisor; не пересоздаёт его молча. Команды подготовки стенда и проверки текущего состояния приведены в STATE.

На готовом стенде с установленными monitoring и target:

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
& './scripts/verify_cluster.ps1'
& '<путь к Python>' './scripts/run_kubernetes_smoke.py'
& '<путь к Python>' './scripts/smoke_kubernetes_writes.py'
& '<путь к Python>' './scripts/smoke_cohort_actuation.py'
& '<путь к Python>' './scripts/smoke_cohort_actuation.py' --quota-failure
& '<путь к Python>' './scripts/smoke_rollout.py' --scenario normal
& '<путь к Python>' './scripts/smoke_rollout.py' --scenario quota
& '<путь к Python>' './scripts/smoke_rollout.py' --scenario crash
& '<путь к Python>' './scripts/smoke_rollout.py' --scenario qos
```

Первая проверка охватывает Helm/RBAC/QoS/rules. Вторая управляет своими loopback forwards и проверяет реальное окно телеметрии после прогрева. Третья получает краткоживущий токен optimizer ServiceAccount, проверяет TLS, ротацию токена, запрет Secrets, Lease, меняет CPU одного Pod и обязательно возвращает исходные ресурсы. Изменение подтверждается status.resources и независимым чтением cgroup v2 из операторского контекста. Токен и CA очищаются после проверки; в evidence не сохраняются. У verifier остаётся локальный fsynced журнал для диагностики.

InPlaceActuator применяет CPU/память ко всей группе с durable Deployment intent, rollback и recovery. Cohort verifier намеренно заменяет один owned Pod и аварийно завершает дочерний процесс; он подтверждает reconciliation и восстановление по intent с новым журналом. Quota verifier проверяет настоящий 403 после частичного применения и полный возврат ресурсов. Запускать эти fault scenarios на собственном исследовательском стенде. RolloutActuator закрепляет accepted in-place resources в template, меняет JVM heap flags с проверкой новых процессов, восстанавливает previous actual config и поддерживает crash recovery. Rollout verifier отдельно проверяет promotion/heap, quota failure, os._exit(23) recovery и Guaranteed QoS. Временные выборки availability отражают Deployment status при опросе и не являются black-box HTTP availability. Полноценный online controller и сравнительные эксперименты ещё разрабатываются. OTLP/Grafana integration имеет отдельные live-проверки. CPU resize smoke не подменяет VPA baseline или сравнительные эксперименты. Port-forward выбирает один backend, поэтому его latency не является прямым измерением производительности Service.

## База знаний

Открыть `obsidian_vault` как хранилище Obsidian и начать с `00_MOC/00_Главная_Карта_Диплома.md`. Ссылки между заметками локальные; база не зависит от облачных аккаунтов.

## Научная честность

Численные тесты на аналитических функциях проверяют математику, но не доказывают ускорение JVM. Результаты курсовых используются как материал для анализа, а не как новые измерения. Производительность, стоимость ресурсов и качество сервиса — разные показатели. Неизмеренные результаты не публикуются как полученные.

VPA infrastructure: pinned VPA1.7.1/Metrics Server0.8.1, отдельный namespace, подписанные kubelet serving certificates и CA проверка Metrics API. Инструкция: [infra/k8s/vpa/README.md](infra/k8s/vpa/README.md). Функциональный VPA Off→Recreate/interlock/reset проверен run462add50d8ba; сравнительные VPA эксперименты ещё предстоят.

OTLP/Collector и3Grafana dashboard: [infra/monitoring/otel/README.md](infra/monitoring/otel/README.md). Java19tests, actual local Collector smoke, live Pod/JVM identity и source-age checks,34livePromQL queries и три просмотренных Grafana PNG. Инструменты: `scripts/install_otel.py`, `scripts/verify_monitoring.py`, `scripts/render_grafana.mjs`. Новый target image: `jvm-opt-target:0.1.0-otel`; параметры heap/resources сохранены. Это функциональные доказательства, сравнительный эффект BO ещё не измерен.
