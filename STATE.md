# Состояние разработки

Дата: 2026-10-19, Europe/Moscow.

## Current Phase & Step
Фаза 5.4a readonly API + live collector acceptance PASS. 80 unit + 27 HTTP integration, strict types 0 errors. Run 673536adb619: 800/800 requests, 9/9 complete steps, age 5.125s, реальный ограниченный SA RBAC и неизменный cohort. Фаза 5.4b–5.5 mutation/resize/rollback ещё не реализована. Следующий шаг — Kubernetes PATCH с optimistic concurrency и Lease/VPA safety по ADR0003.
## Completed
Фаза 5.2–5.3 Helm/monitoring/RBAC/QoS/rules: PASS 16 checks, foundation 0 errors, Obsidian 19 заметок; checkpoint 56d0cc0. Live collector и actuator остаются открытыми.

Фаза 0: каталоги, сохранённое задание + SHA-256, ROADMAP, README, требования R01–R18, ADR, шесть заметок и валидатор навигации. Коммит `d3d78f4`.
Фаза 1: domain.py, objective.py, политики SLO/quality, Pareto front и 20 доменных тестов. Коммит `5548ba2`.
Фаза 2.1–2.3: surrogate.py, acquisition.py, search.py, 20 дополнительных numerical/search tests и заметка. Коммит `3f94a6a`.
Фаза 2.4–2.5: online.py, journal.py, direct baselines, 61 тест в полном suite, strict Pyright 0 ошибок. Коммит `3fbc52d`.
Фаза 3: Java 21/Spring Boot 3.5.16, 13 JUnit/HTTP tests, JAR и Docker smoke, cgroups v2, 2 заметки, первые главы. Коммит `2fbdb41`.
Фаза 4.1–4.2: open-loop load generator, 5 scenarios, 68 unit + 5 loopback integration tests, strict types и 80/80 real-JAR measured requests. Коммит `27a50c6`.
Фаза 4.3: typed Prometheus API, parser/retries/deadline, 76 unit + 10 HTTP integration и strict types; live Prometheus 3.15.0/JVM тест. Коммит `3db9a26`.
Фаза 4.4 identity: JVM prefix+UUID, GC buckets, 16 Java tests и повторные JAR/Docker/Prometheus smoke. Коммит `44ec1a6`.
Фаза 4.4 collector: alignment/freshness/cohort, GC quantile, 80 unit + 16 HTTP integration tests и strict types. Коммит `9c5c553`; live collector acceptance остаётся открытым до Kubernetes.

## Test Status
Актуально 5.4a: scripts/test.ps1 -TypeCheck PASS: 80 unit + 27 HTTP integration, strict Pyright 0 errors. scripts/run_kubernetes_smoke.py PASS: measured 800/800, 9/9 complete steps, max age 5.125s, heap 143.631MiB, working set 518.945MiB, CPU 0.053825 cores, GC p99 2.09049ms. Это функциональная проверка через port-forward одного backend, не сравнительный experiment. Evidence phase-5-live-telemetry-673536adb619.json + managed-run.txt и raw request logs. Исторические failed runs 89ba4bad443f (cadvisor source stale) и b6ecb83a8281 (старые forwards lost после kubelet restart) сохранены. Три kubelet реально используют housekeeping 2s, nodes Ready, target restarts 0. Target Helm revision 2 включает readonly ReplicaSet RBAC. Wrapper-owned PIDs 19800/29152/23912 после PASS отсутствуют; cleanup подтверждён.

Toolchain PASS: kind v0.33.0/go1.26.7, Helm v3.22.1, SHA-256 совпали. Cluster PASS: 1 control-plane + 2 workers Ready, Kubernetes server v1.36.4/client v1.36.1, containerd 2.3.4. Логи phase-5-toolchain.txt и phase-5-cluster-create.txt. Собственный target Helm lint --strict: 1 chart linted, 0 failed; template создан в artifacts/runtime/target-rendered.yaml. Monitoring chart 92.10.1/operator v0.94.1 установлен: Helm revision 2 deployed. Target chart revision 1 deployed. scripts/verify_cluster.ps1 PASS: 16 checks, пять invalid configurations rejected, Guaranteed server dry-run, семь RBAC allow/deny, два Ready Burstable pod на разных worker, promtool SUCCESS: 6 rules found. Evidence phase-5-cluster-validation.{txt,json}. Реальные series JVM имеют job=target/pod_uid/jvm_run_id, cAdvisor job=kubelet-cadvisor/container=target. Полное collector window acceptance ещё не выполнено.
Актуальный collector suite: 80 unit + 16 real HTTP integration tests, OK, strict Pyright `0 errors, 0 warnings, 0 informations`. Лог docs/evidence/phase-4-telemetry-tests.txt. Проверены hand-computed GC p99=98.2ms, joint memory peak=400MiB, common coverage, stale/missing samples, changed pod/container/process, duplicate scrape и actual GC counter consistency. Live Kubernetes collector пока НЕ проверен.
Актуальный identity substep: Maven verify — BUILD SUCCESS, 16 tests, 0 failures/errors/skips (docs/evidence/phase-4-identity-java-tests.txt). JAR/Docker/Prometheus smoke PASS; новые evidence phase-4-identity-{jar,docker,prometheus}.json. JVM run = prefix + UUID; GC pause buckets проверены реальной аллокацией. Текущий JAR SHA-256 2b8ce1fe296e7f4788316edd9827c7b06c108cd7493c925486df9a968c71bf78; Docker ID sha256:443833a234d5f29668dd0cd861cdc770f9cab2333662844986775ed5f290ed98. Старые phase-3/phase-4 evidence ниже являются историческими результатами прежнего кода.
Последний полный suite: `scripts/test.ps1 -PythonExecutable <bundled Python>`: `Ran 61 tests in 0.805s ... OK`. Лог: docs/evidence/phase-2-complete-tests.txt. Pyright 1.1.407 в strict mode: `0 errors, 0 warnings, 0 informations`; лог docs/evidence/phase-2-types.txt. Для Pyright требуется разрешённый запуск дочернего Python; в sandbox он не находит NumPy, хотя standalone Python работает.
Фаза 4: финальный `scripts/test.ps1 -PythonExecutable <bundled Python> -TypeCheck` — 68 unit + 5 loopback HTTP integration tests, оба OK, strict Pyright `0 errors, 0 warnings, 0 informations`. Лог docs/evidence/phase-4-load-tests.txt. Тесты выявили coarse Windows time.monotonic/asyncio early wake и независимые wall-clock anchors; исправлено на perf_counter, повторную проверку deadline и одну timeline для warmup/measure. aiohttp 3.14.5 установлен в .tools/python; pip-created ACL недоступны из sandbox, проверки с зависимостями запускать require_escalated. Системные ACL не менялись.
`scripts/smoke_java.py --load-generator`: PASS, 10/10 warmup и 80/80 measured arrivals, dropped=0, совпадение JVM counter. Доказательство docs/evidence/phase-4-jar-load.json и raw log docs/evidence/phase-4-jar-requests-1d05fb9f.jsonl. Это функциональная проверка, не экспериментальное сравнение BO.
Фаза 4.3: `scripts/test.ps1 ... -TypeCheck` — 76 unit + 10 HTTP integration, OK; strict types 0 ошибок. Лог docs/evidence/phase-4-prometheus-tests.txt. `scripts/smoke_prometheus.py`: PASS, настоящий Prometheus 3.15.0, up=1, 3 heap series, 90 JVM completions, 4 range points, age=0.153s. JSON docs/evidence/phase-4-prometheus-live.json; image digest sha256:efd719c99d83b060d9daefdcf00360461adf279f45ef5391f8d111892118753e. Own smoke containers/network cleaned up. Первый smoke без self-scrape не нашёл prometheus_build_info; конфигурация исправлена и live run повторён.
Java: Maven 3.9.15 `-B -ntp -Dmaven.repo.local=<workspace>/.tools/m2 -f src/target-service/pom.xml verify`: BUILD SUCCESS, Tests run: 13, Failures: 0, Errors: 0, Skipped: 0. Лог docs/evidence/phase-3-java-tests.txt.
JAR: `python scripts/smoke_java.py --java <JDK21 java.exe>`: PASS, 32/32 запросов четырёх профилей; реальные counters, Xms=67108864, Xmx=268435456 и G1 GC подтверждены. JSON docs/evidence/phase-3-jar-smoke.json. JAR SHA-256 d81402db7453a87e2a4c67b423eb58c05cb6cc265919ad430babdd9d1252e81a.
Docker: `python scripts/smoke_docker.py`: PASS, 8/8 запросов, UID 999, cgroups v2 memory.max=536870912 и cpu.max=100000/100000, JVM видит 1 CPU, Xmx=268435456. JSON docs/evidence/phase-3-docker-smoke.json. Образ jvm-opt-target:0.1.0, ID sha256:478f394873fb390d8ce0c453abf4846b5ef42c01a89e600e8e3844e224f02b71. Тестовый контейнер удалён после проверки владения. Base JRE закреплён digest в Dockerfile. Kubernetes ещё не проверялся.
Проверены реальные команды: `java -version` — Temurin 21.0.11; `kubectl version --client` — v1.36.1.
Историческая ошибка первичной инвентаризации (Docker Engine отсутствовал) устранена; актуальные runtime-проверки приведены выше. Текущая ветка codex/jvm-online-optimization, HEAD eab8908 при возобновлении, рабочее дерево было чистым.

## Obsidian Sync
Двадцать заметок; добавлена 18_Runtime_Kubernetes_и_свежесть с разбором API, quantities, ownership и трёх live runs; MOC синхронизирован. ADR0003 принят как план реализации durable resource intent; не считать актуатор завершённым. В thesis рабочие 00,01,02,03,06; эмпирическая глава и итоговое заключение ещё не написаны.

## Next Immediate Action
Начать 5.4b–5.5: реализовать typed PATCH (JSON Patch tests UID/resourceVersion; не повторять слепо неоднозначные writes), API capability discovery pods/resize, VPA interlock и single-writer Lease. Затем actuator с реальным in-place resize CPU и обратно, проверкой containerStatuses.resources и неизменности JVM; rollout для heap с подтверждённым rollback. ADR0003 описывает durable annotation intent для Pod-only trial и отдельную promotion в Deployment template. Readonly RuntimeReader/collector уже прошёл live: повторять acceptance лишь после меняющих контракт правок. Скрипт scripts/run_kubernetes_smoke.py сам владеет loopback transport и делает cleanup. Старые manual forwards 70476/66781 terminal lost connection; manual API proxies 73460/93608 закрываются на checkpoint. Использовать только artifacts/runtime/kubeconfig-kind.yaml/context kind-jvm-opt. Не пересоздавать cluster. Безопасность writes требует отдельных живых тестов, текущий PASS относится к чтению и измерениям.
## Команды и ограничения среды

- Bundled Python: `C:/Users/User/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe`; NumPy 2.3.5 встроен.
- Maven: `C:/Program Files/Maven/apache-maven-3.9.15/bin/mvn.cmd`; локальный repo `<workspace>/.tools/m2`.
- Java: `C:/Program Files/Eclipse Adoptium/jdk-21.0.11.10-hotspot/bin/java.exe`.
- `scripts/test.ps1 -PythonExecutable <bundled Python> -TypeCheck` запускает все Python unit/integration + strict Pyright. Для aiohttp/Pyright нужны require_escalated из-за read ACL pip-created folders/дочернего Python, обычный sandbox не находит установленные модули. Не ослаблять системные права ради обхода.
- Docker CLI named pipe требует require_escalated. Docker Server 29.8.2 / Desktop 4.94.0 проверен, 12 CPU и 7966240768 bytes RAM. Собственный образ jvm-opt-target:0.1.0; base JRE и Prometheus закреплены digest.
- Windows Python tempfile mode 0700 создаёт недоступные sandbox каталоги: test scratch создаются с наследованием прав в artifacts/test-runs; удаление только после проверки resolved path внутри root.
- Все shell-команды начинают с `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`; Python UTF-8 и кавычки для кириллических путей обязательны. MAVEN_OPTS задаёт file.encoding/sun.stdout.encoding/sun.stderr.encoding UTF-8.
- Git metadata read-only в sandbox: локальные commit выполнять разрешённым require_escalated git, identity `Codex <codex@localhost>` через параметры -c; пользовательский Git config не менялся. Ветка codex/jvm-online-optimization. Исходные private coursework extracts оставлены и игнорируются.

## Ещё не выполнено

Полная telemetry aggregation, Kubernetes actuator/RBAC/QoS/resize/VPA, Helm/monitoring dashboards, safety controller/rollback/lease, живой online E2E, сравнительные эксперименты и статистика, финальные главы 04/05, полный построчный Obsidian walkthrough и итоговый аудит R01–R18. Наличие готового ядра не означает завершение системы. Не маркировать goal complete до доказательства всех требований.

## Объём обязательств
Полное задание: `C:/Users/User/.codex/attachments/92f4ebbd-b94e-4873-8a5c-e915ba693418/pasted-text-1.txt`.
Система должна включать Java 21 target-service, online Bayesian optimizer с гибридными метаэвристиками, генератор нагрузки, реальную интеграцию Prometheus/Kubernetes, requests/limits/QoS/RBAC/VPA/in-place resize, тесты, академические главы и подробную связанную базу Obsidian. Фаза 0 не является завершением цели.






