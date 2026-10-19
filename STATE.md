# Состояние разработки

Дата: 2026-10-19, Europe/Moscow.

## Current Phase & Step
Фаза 4.4, identity substep завершён: Java/JAR/Docker/Prometheus проверки пройдены; checkpoint. Следующий substep — telemetry aggregation/coverage, ещё не начат.

## Completed
Фаза 0: каталоги, сохранённое задание + SHA-256, ROADMAP, README, требования R01–R18, ADR, шесть заметок и валидатор навигации. Коммит `d3d78f4`.
Фаза 1: domain.py, objective.py, политики SLO/quality, Pareto front и 20 доменных тестов. Коммит `5548ba2`.
Фаза 2.1–2.3: surrogate.py, acquisition.py, search.py, 20 дополнительных numerical/search tests и заметка. Коммит `3f94a6a`.
Фаза 2.4–2.5: online.py, journal.py, direct baselines, 61 тест в полном suite, strict Pyright 0 ошибок. Коммит `3fbc52d`.
Фаза 3: Java 21/Spring Boot 3.5.16, 13 JUnit/HTTP tests, JAR и Docker smoke, cgroups v2, 2 заметки, первые главы. Коммит `2fbdb41`.
Фаза 4.1–4.2: open-loop load generator, 5 scenarios, 68 unit + 5 loopback integration tests, strict types и 80/80 real-JAR measured requests. Коммит `27a50c6`.
Фаза 4.3: typed Prometheus API, parser/retries/deadline, 76 unit + 10 HTTP integration и strict types; live Prometheus 3.15.0/JVM тест. Коммит `3db9a26`.

## Test Status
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
Шестнадцать заметок; добавлена 14_Процесс_JVM_и_испытание, ADR 0002, обновлены Java walkthrough/README/MOC. В thesis рабочие 00,01,02,03,06; эмпирическая глава и итоговое заключение ещё не написаны.

## Next Immediate Action
1. Прочитать STATE/ROADMAP, выполнить git status. Последний функциональный checkpoint 3db9a26; незавершённых exec-сессий нет. Smoke-контейнеры/сети удалены, Docker Desktop остаётся запущенным для дальнейшей работы.
2. Сначала оформить ADR об идентичности JVM и trial. Сейчас Java common tag `trial_id` берётся из startup env TRIAL_ID. При in-place resize процесс не меняется, поэтому этот tag нельзя выдавать за новый trial. В application.properties/WorkloadController.java переименовать startup identity в JVM_RUN_ID / jvm_run_id / jvmRunId, обновить реальные HTTP/JAR/Docker/Prometheus smoke и заметки. Отдельный controller trial привязывать через точное окно, pod UID и фактическую конфигурацию. Исторические raw evidence не переписывать; новые проверки сохранять с новым fingerprint.
3. В application.properties включить `management.metrics.distribution.percentiles-histogram.jvm.gc.pause=true` и осмысленные SLO buckets; проверить, что /actuator/prometheus отдаёт jvm_gc_pause_seconds_bucket. Пересобрать Maven/JAR/образ после изменений и повторить затронутые smoke.
4. Реализовать telemetry.py: scope namespace/pods+UID/container/JVM run, per-pod CPU/memory/heap/throttle query_range, timestamp()-based age, aligned grid и общая coverage всех ожидаемых pod. Не принимать заполненный range query за свежие scrape samples. Не превращать пустые/NaN series в ноль. Restarts/OOM и неизменность cohort получить из обязательного снимка Kubernetes до/после окна, не назначать default=0. GC p99=0 допустим только при явно измеренном нуле GC events; отсутствие ряда не означает ноль. Сохранять исходные query results для аудита.
5. После numerical/parser tests и Obsidian checkpoint подготовить isolated kind/Helm и проверить настоящую telemetry на кластере. Официальные версии уже проверены GitHub API: kind v0.33.0, Helm v3.22.1; бинарники ещё не скачаны. Проверять SHA-256 официальных загрузок. Клиент kubectl v1.36.1; existing minikube context не доказывает живой кластер. Не менять чужой кластер и глобальный kubeconfig: отдельный kubeconfig в artifacts/runtime (игнорируется Git).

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
