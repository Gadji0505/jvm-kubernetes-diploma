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

InPlaceActuator применяет CPU/память ко всей группе с durable Deployment intent, rollback и recovery. Cohort verifier намеренно заменяет один owned Pod и аварийно завершает дочерний процесс; он подтверждает reconciliation и восстановление по intent с новым журналом. Quota verifier проверяет настоящий 403 после частичного применения и полный возврат ресурсов. Запускать эти fault scenarios на собственном исследовательском стенде. RolloutActuator закрепляет accepted in-place resources в template, меняет JVM heap flags с проверкой новых процессов, восстанавливает previous actual config и поддерживает crash recovery. Rollout verifier отдельно проверяет promotion/heap, quota failure, os._exit(23) recovery и Guaranteed QoS. Временные выборки availability отражают Deployment status при опросе и не являются black-box HTTP availability. Замкнутый controller прошёл протокольные HTTP-тесты; его live E2E и сравнительные эксперименты ещё разрабатываются. OTLP/Grafana integration имеет отдельные live-проверки. CPU resize smoke не подменяет VPA baseline или сравнительные эксперименты. Port-forward выбирает один backend, поэтому его latency не является прямым измерением производительности Service.

## Online controller: проверенная протокольная реализация

`src/optimizer-engine/jvm_optimizer/controller.py` связывает настоящие HTTP clients, Lease, оба actuator, open-loop load generator, TelemetryCollector и OnlineOptimizer. `TrialLedger` сохраняет decision перед accept/rollback и сшивает model journal после сбоя. При новом контексте/эпохе нужна измеренная baseline; её неуспех запрещает exploration. Валидный SLO violation обучает constraints после отката; отсутствие метрик разрешает pending как failure без выдуманного score. Stop/cancel выполняют bounded recovery до release Lease; частичный raw load log сохраняется с interrupted и fsync.

Реализация проверена HTTP state-machine tests, включая повторное открытие журналов, in-place/rollout, отказ Prometheus, VPA interlock, image/spec/program fingerprint и safety revoke при смене процесса. Данные метрик этих тестов — объявленные протокольные fixtures. Typed CLI new/resume/recover проверен в отдельных процессах; Linux runner проверен настоящим check Job; живой online E2E остаётся следующим этапом; сравнительные результаты BO ещё не получены.

Service attribution добавлена21окт: controller требует ServiceRef, pinned Service UID/spec и точный EndpointSlice→Pod UID/IP/port proof по границам окна. Удалённый/изменённый Service не мешает безопасному rollback; публичный descriptor сохраняется в ledger schema3 для reopen. Live read-only `scripts/smoke_service_route.py` с TLS/optimizer SA прошёл fa42fdca769d,22clusterchecks PASS; Helm revision4 добавила только scoped чтение и сохранила процессы target. Это control-plane proof, а не in-cluster HTTP benchmark; полный live online E2E ещё предстоит.

`ControllerPolicy.change_limits` ограничивает шаг шести параметров. Предложения сразу генерируются внутри допустимого региона, а GP сохраняет глобальные координаты. Нулевая delta фиксирует ось для абляций. При исчерпании небольшого региона выполняются новые физические remeasurements с новыми trial ID и нагрузкой; старые метрики не копируются. Default caps — объявленная лабораторная политика, а не гарантия выполнения SLO. Numerical/file/HTTP regression:137unit+110HTTP, strict0. После последней защиты JSON от overflow/deep nesting повторены 7 parser/runtime и 3 subprocess tests; strict0.

Команды `python -m jvm_optimizer.cli check|new|resume|recover` и профиль стенда описаны в [infra/optimizer/README.md](infra/optimizer/README.md). Общий budget включает прерванные пробы; recover не генерирует нагрузку. Runtime binding фиксирует фактические версии Python/NumPy/aiohttp и SHA-256 исходников. Проверены SIGTERM, hard exit дочернего процесса и восстановление новым holder после Lease TTL. Явный сброс persistent failure budget требует новой baseline, сохраняя историю GP. Это пока subprocess/HTTP evidence, а не live BO benchmark.

## База знаний

Открыть `obsidian_vault` как хранилище Obsidian и начать с `00_MOC/00_Главная_Карта_Диплома.md`. Ссылки между заметками локальные; база не зависит от облачных аккаунтов.

## Научная честность

Численные тесты на аналитических функциях проверяют математику, но не доказывают ускорение JVM. Результаты курсовых используются как материал для анализа, а не как новые измерения. Производительность, стоимость ресурсов и качество сервиса — разные показатели. Неизмеренные результаты не публикуются как полученные.

VPA infrastructure: pinned VPA1.7.1/Metrics Server0.8.1, отдельный namespace, подписанные kubelet serving certificates и CA проверка Metrics API. Инструкция: [infra/k8s/vpa/README.md](infra/k8s/vpa/README.md). Функциональный VPA Off→Recreate/interlock/reset проверен run462add50d8ba; сравнительные VPA эксперименты ещё предстоят.

OTLP/Collector и3Grafana dashboard: [infra/monitoring/otel/README.md](infra/monitoring/otel/README.md). Java19tests, actual local Collector smoke, live Pod/JVM identity и source-age checks,34livePromQL queries и три просмотренных Grafana PNG. Инструменты: `scripts/install_otel.py`, `scripts/verify_monitoring.py`, `scripts/render_grafana.mjs`. Новый target image: `jvm-opt-target:0.1.0-otel`; параметры heap/resources сохранены. Это функциональные доказательства, сравнительный эффект BO ещё не измерен.

Linux runner и immutable Job/PVC: [infra/optimizer/CONTAINER.md](infra/optimizer/CONTAINER.md). Offline build/11hash-locked wheels/3node actual CRI mapping/Job exit0 UID10001 подтверждены. Runtime identity также учитывает importable Python/native bytes, libc и BLAS setting. 138unit+110HTTP regression/strict0 и3packaging testsPASS. Check Job не измеряет JVM и не обучает модель; проверка OOM-сигналов и live online E2E выполняются отдельно.

Java OOM sensor:25JUnit/HTTP/OTLP PASS; реальный Docker child OOM дал kernel/HTTP/Prometheus oom_kill0→1 при неизменном JVM UUID и restart0. Локальный image0.1.0-oom проверен, fault container удалён. Прежний вывод OOM0 по одним рестартам был неполным. Python snapshot/ledger schema4 safety integration реализована и проходит протокольные проверки; новый Java image развёрнут, actual baseline пройдена; initial/Bayesian/fault E2E остаются следующими шагами.

Kernel OOM safety в controller: initial counters сохраняются рядом с applied cohort, delta охватывает warmup/measure/drain; OOM при resize/startup отвергает пробу до нагрузки. Missing/reset/source change запрещают measurement/accept, но не resource rollback. Перед learning fresh counter сверяется с durable initial proof, включая reopening pending accept. Schema3 требует явной миграции, исходные журналы не удаляются. Это проверки по границам, а не непрерывная гарантия отсутствия будущего OOM.

Актуальный Python regression после OOM integration:148unit+121HTTP,strict0; Java25testsPASS. Updated Linux runner image801a3522.../source9f0ad38e... прошёл offline check; cluster использует новый pinned Java image Helmrev5; controller впервые выполнил actual online baseline.

Первый реальный online Job `jvm-optimizer-online-6-5a-new` завершился0:1baseline accepted,1observation,0failed, pendingnull. Через ClusterIP Service получены800/800warmup и1200/1200measuredsuccess, p95=3.391ms,p99=10.189ms,13/13freshsteps, exactkernelkilldelta0/restart0. TLS/SA/directService и три журнала работают совместно. Все raw files экспортированы с PVC readonly helper, независимо проверены hash chains/counts/quantiles/route brackets; [данные](docs/evidence/phase-6-online-baseline/verification.json), [глава4](thesis/04_experiments_and_results.md). Это функциональная baseline, не сравнительный результат BO; resume/search/fault scenarios ещё открыты.

Реальный `resume` новым процессом продолжил ту же сессию до общего бюджета3. Начальное предложение измерено и откатилось, байесовское — принято; получены3наблюдения без технических сбоев. Исходная baseline и префиксы журналов сохранены byte-for-byte. Независимые API/JVM/kernel проверки подтвердили принятую конфигурацию: heap192/512Mi, CPU450/1000m, memory512/1024MiB. Новый `recover` не породил нагрузки. [Данные трёх проб](docs/evidence/phase-6-online-three-trials/verification.json). Это функциональное доказательство обучения и применения решений; статистическое сравнение алгоритмов и аварийные Kubernetes E2E ещё предстоят.

Реальные process faults проверены: главный optimizer завершён137 во время trial4; новый recover после65.311s Lease guard вернул actual safe state и сохранил3наблюдения, добавив1failure без measurement. SIGTERM во время нового remeasure привёл к штатному exit0, fsynced interrupted log и освобождению Lease. Итого5attempts/3observations/2failures; новая нагрузка при recovery не запускалась. [Hard-crash proof](docs/evidence/phase-6-online-crash-recovery-proof.json), [SIGTERM proof](docs/evidence/phase-6-online-term-proof.json). Prometheus outage и Kubernetes OOM/restart ещё предстоят.


Функциональная кампания online-6-5a завершила9попыток (не сравнительный benchmark):5observations/4failures/pendingnull. После explicitreset7 выполнен новый realbaseline с сохранением старой истории. Trial8 принят: actualsafe Xms192/Xmx448MiB,CPU400/1200m,memory448/896MiB. В trial9 физический Kubernetes group OOM дал local victims3/group1 и main CRI OOMKilled137; controller записал ServiceRouteError, не создал measurement9 и откатил candidate к safe8. Все2000HTTPrequests9 были успешны; распределение по Pod не измерено. Исходный faulthelper FAIL на неверной localmax-проверке сохранён; independent physical/recovery proofs проверены, parentbeforecounterdelta не заявляется. Источники: docs/evidence/phase-6-online-kube-oom-recovered/, phase-6-online-kube-oom-physical-proof.json иphase-6-online-kube-oom-recovery-proof.json. Старый faultedPod/fixture отсутствуют, оба safePod restart0. Helm defaults не обновлять поверх этой bound history; дальнейшее изменение engine source требует новой сессии/runtime binding. Сравнения direct/static/random/VPA/BO, абляции и статистика ещё не выполнены.
