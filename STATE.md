# Состояние разработки

Дата: 2026-10-19, Europe/Moscow.

## Current Phase & Step
5.6b functional VPA завершён, готов к checkpoint. Run462add50d8ba terminalPASS: Off recommendation, Recreate real updater/admission, обаактора blocked, actual requests100m/640Mi, limits/heap unchanged, finalmaintenance reset500m/512Mi на2новыхJVM restart0. VPA оставленOff. Suite59310 terminalPASS92unit+60HTTP strict0.

## Completed
Фаза5.6a infrastructure: checkpointb4b80cd;89unit+60HTTP,strict0;4controllersReady,Metrics API3nodes с TLS,24заметки. Workload baseline pending.

Фаза5.4c: checkpoint58f6c6f. 83 unit +60 HTTP, strict types0; live normal/quota/crash/QoS PASS, baseline restored,23 заметки, foundation0.

Фаза 5.5 InPlaceActuator: checkpoint f269b8a. Реальные cohort CPU/memory apply/accept/rollback, accepted-intent reconciliation нового Pod, os._exit(23) recovery новым holder/Journal и quota403 partial rollback PASS. 80 unit + 50 HTTP integration, strict types 0 errors, foundation0, 22 заметки. Post-actuation collector3729ec391db5 PASS. Wrapper PIDs24752/24020/19460 отсутствуют, cleanup подтверждён; credentials удалены. Rollout/promotion ещё открыты.

Фаза 5.4b primitives и обратимый single-Pod resize verifier: checkpoint af67207. 80 unit + 38 HTTP integration, strict types 0 errors, foundation 0 errors, 21 заметка. Live run 4950f2765e0a доказал TLS/SA rotation, Secrets deny, Lease exclusion, CAS reject, kernel quota/weight и полный возврат ресурсов без restart. Production cohort actuator ещё не реализован.

Фаза 5.4a: readonly Kubernetes API, проверка owner chain и bracketed runtime, quantities, source freshness, live collector acceptance и 20 заметок — checkpoint bfee063. Полный suite 80 unit + 27 HTTP integration, strict types 0 errors. Run 673536adb619 PASS, managed forwards cleaned up. Mutation/resize/rollback остаются открытыми.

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
Актуально5.6b: phase-5-vpa-baseline-tests.txt PASS92unit+60HTTP,Pyright0. Live59923 terminal0:run462add50d8ba PASS. Rawjournal/EventEvictedByVPA/vpaUpdates подтверждают causal attribution. Baseline500m/512Mi→VPA100m/640Mi→500m/512Mi; heap128/512Mi,limits1000m/1024Mi сохранены. Reset UID disjoint с VPA cohort; finalpods584f6f59df-b624c/m2qfz restart0. VPA Off; temporary token/CA удалены.

Актуально5.6a: phase-5-vpa-infrastructure-tests-final.txt PASS89unit+60HTTP, Pyright0. phase-5-vpa-secure-aggregation.txt terminal PASS:4deploymentsReady,Metrics API всех3nodes. Исторические failed/aborted logs сохранены. Docker Desktop после остановки запущен hidden; existing kind не пересоздавался. Новые node IP вызвали TLS SAN mismatch; проверенные новые CSR одобрены, TLS не отключён. У target после Docker restart по1restart; прежние baseline restart0 исторические.

Актуально 5.4c: scripts/test.ps1 -TypeCheck PASS: 83 unit + 60 HTTP integration, strict Pyright 0 errors (phase-5-rollout-tests.txt). Normal promotion18.41s/heap18.40s; quota FailedCreate и rollback; crash exit23 + новый holder/journal восстановили previous config за50.64s с TTL; Guaranteed на обоих Pod и возврат Burstable. Live telemetry95e03d873aa6 PASS: 800/800 requests, 9/9 steps, restart0/OOM0. Числовой Java21 probe phase-5-jvm-options-live.json подтвердил heap и сохранение NBSP в option.

Актуально 5.5: scripts/test.ps1 -TypeCheck PASS: 80 unit + 50 HTTP integration, strict Pyright 0 errors; docs/evidence/phase-5-actuation-tests.txt. Реальный cohort run 589e10e7cde8 PASS: CPU500/1000->600/1100m, memory512/1024->576/1152MiB на обоих Pod, status+kernel checks; accepted replacement reconcile; whole-cohort rollback; child os._exit(23); новый holder/новый Journal восстановили previous config после observed TTL (recovery33.38s). Quota run9a2bdd7996d4 PASS: первый request2100m применён, второй отклонён403 (sum4200m>quota4000m), все resources возвращены безrestart. Исторический fail4f7d05ea016b и restore8a3c033bf625 сохранены. Post-actuation collector18121 terminal PASS: run3729ec391db5, 800/800 requests, 9/9 points, max age5.67s, restart0, OOM0; transport run12e108d4d0.

Актуально 5.4b: scripts/test.ps1 -TypeCheck PASS, 80 unit + 38 HTTP integration, strict types 0 errors; docs/evidence/phase-5-coordination-tests.txt. scripts/smoke_kubernetes_writes.py PASS: run 4950f2765e0a, TLS CA verified, rotated SA token, Secrets403, LeaseBusy второго writer, staleRV отклонён. CPU request/limit 500/1000 -> 600/1100 -> 500/1000m; kernel quota/period 100000/100000 -> 110000/100000 -> original, weight59->67->59. JVM availableProcessors1->2->1, restart0, UID/containerID/JVM UUID/heap неизменны. Token/CA удалены. Run 4e7662c8ae83 исторический FAIL на snapshot transition, возврат ресурсов после него отдельно подтверждён. Run 370e1385bbd0 PASS status-based; 4950f2765e0a добавил независимый kernel observer из operator context. Lease release подтверждён. Foundation PASS 0 errors, 21 заметка.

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
24 заметки. Добавлена 22_VPA_и_подписанные_сертификаты_kubelet и инфраструктурная инструкция; добавлена 21_Rollout_JVM_и_закрепление_ресурсов; MOC/README/ADR0004 синхронизированы: promotion, actual-config rollback, durable recovery, server dry-run, ASCII JVM option parser, QoS live evidence. Главы04/05 и полный построчный walkthrough остаются открытыми.

## Next Immediate Action
Сохранить checkpoint5.6b после foundation/diff. Далее5.3 остаток: реальная OTel интеграция и Grafana dashboards. Изучить pinned Java agent/Collector первоисточники; обеспечить единый JVM process identity до agent startup (не выдавать PodUID за полный JVM UUID), исключить duplicate scraping core job=target. Написать dashboards на проверенных metric names/labels и live проверить Collector+Grafana API без публикации credentials. Затем полноценный controller6.x, нагрузка изкластерачерезService, comparativeexperiments7, главы04/05, exhaustivewalkthrough/audit. VPA инфраструктура установлена, jvm-target-baseline Off. Не пересоздавать kind; после Dockerrestart IP могутпоменяться—проверить TLS CSR с helper передметриками.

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

Сравнительные VPA эксперименты; Grafana dashboards и OTel; замкнутый safety controller и живой online E2E; сравнительные эксперименты и статистика; финальные главы 04/05; полный построчный Obsidian walkthrough и итоговый аудит R01–R18. Telemetry, RBAC/QoS, cooperative Lease и низкоуровневый CPU resize/restore уже имеют live evidence, но это не завершает весь контур. Наличие готового ядра не означает завершение системы. Не маркировать goal complete до доказательства всех требований.

## Объём обязательств
Полное задание: `C:/Users/User/.codex/attachments/92f4ebbd-b94e-4873-8a5c-e915ba693418/pasted-text-1.txt`.
Система должна включать Java 21 target-service, online Bayesian optimizer с гибридными метаэвристиками, генератор нагрузки, реальную интеграцию Prometheus/Kubernetes, requests/limits/QoS/RBAC/VPA/in-place resize, тесты, академические главы и подробную связанную базу Obsidian. Фаза 0 не является завершением цели.
