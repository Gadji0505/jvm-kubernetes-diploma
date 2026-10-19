# Состояние разработки

Дата: 2026-10-19, Europe/Moscow.

## Current Phase & Step
Фаза 4.3 реализована, прошла protocol tests и live Prometheus/JVM smoke; checkpoint. Затем 4.4 — telemetry window/coverage/attribution и сбор Measurement, параллельно подготовка isolated kind infra.

## Completed
Фаза 0: каталоги, сохранённое задание + SHA-256, ROADMAP, README, требования R01–R18, ADR, шесть заметок и валидатор навигации. Коммит `d3d78f4`.
Фаза 1: domain.py, objective.py, политики SLO/quality, Pareto front и 20 доменных тестов. Коммит `5548ba2`.
Фаза 2.1–2.3: surrogate.py, acquisition.py, search.py, 20 дополнительных numerical/search tests и заметка. Коммит `3f94a6a`.
Фаза 2.4–2.5: online.py, journal.py, direct baselines, 61 тест в полном suite, strict Pyright 0 ошибок. Коммит `3fbc52d`.
Фаза 3: Java 21/Spring Boot 3.5.16, 13 JUnit/HTTP tests, JAR и Docker smoke, cgroups v2, 2 заметки, первые главы. Коммит `2fbdb41`.
Фаза 4.1–4.2: open-loop load generator, 5 scenarios, 68 unit + 5 loopback integration tests, strict types и 80/80 real-JAR measured requests. Коммит `27a50c6`.

## Test Status
Последний полный suite: `scripts/test.ps1 -PythonExecutable <bundled Python>`: `Ran 61 tests in 0.805s ... OK`. Лог: docs/evidence/phase-2-complete-tests.txt. Pyright 1.1.407 в strict mode: `0 errors, 0 warnings, 0 informations`; лог docs/evidence/phase-2-types.txt. Для Pyright требуется разрешённый запуск дочернего Python; в sandbox он не находит NumPy, хотя standalone Python работает.
Фаза 4: финальный `scripts/test.ps1 -PythonExecutable <bundled Python> -TypeCheck` — 68 unit + 5 loopback HTTP integration tests, оба OK, strict Pyright `0 errors, 0 warnings, 0 informations`. Лог docs/evidence/phase-4-load-tests.txt. Тесты выявили coarse Windows time.monotonic/asyncio early wake и независимые wall-clock anchors; исправлено на perf_counter, повторную проверку deadline и одну timeline для warmup/measure. aiohttp 3.14.5 установлен в .tools/python; pip-created ACL недоступны из sandbox, проверки с зависимостями запускать require_escalated. Системные ACL не менялись.
`scripts/smoke_java.py --load-generator`: PASS, 10/10 warmup и 80/80 measured arrivals, dropped=0, совпадение JVM counter. Доказательство docs/evidence/phase-4-jar-load.json и raw log docs/evidence/phase-4-jar-requests-1d05fb9f.jsonl. Это функциональная проверка, не экспериментальное сравнение BO.
Фаза 4.3: `scripts/test.ps1 ... -TypeCheck` — 76 unit + 10 HTTP integration, OK; strict types 0 ошибок. Лог docs/evidence/phase-4-prometheus-tests.txt. `scripts/smoke_prometheus.py`: PASS, настоящий Prometheus 3.15.0, up=1, 3 heap series, 90 JVM completions, 4 range points, age=0.153s. JSON docs/evidence/phase-4-prometheus-live.json; image digest sha256:efd719c99d83b060d9daefdcf00360461adf279f45ef5391f8d111892118753e. Own smoke containers/network cleaned up. Первый smoke без self-scrape не нашёл prometheus_build_info; конфигурация исправлена и live run повторён.
Java: Maven 3.9.15 `-B -ntp -Dmaven.repo.local=<workspace>/.tools/m2 -f src/target-service/pom.xml verify`: BUILD SUCCESS, Tests run: 13, Failures: 0, Errors: 0, Skipped: 0. Лог docs/evidence/phase-3-java-tests.txt.
JAR: `python scripts/smoke_java.py --java <JDK21 java.exe>`: PASS, 32/32 запросов четырёх профилей; реальные counters, Xms=67108864, Xmx=268435456 и G1 GC подтверждены. JSON docs/evidence/phase-3-jar-smoke.json. JAR SHA-256 d81402db7453a87e2a4c67b423eb58c05cb6cc265919ad430babdd9d1252e81a.
Docker: `python scripts/smoke_docker.py`: PASS, 8/8 запросов, UID 999, cgroups v2 memory.max=536870912 и cpu.max=100000/100000, JVM видит 1 CPU, Xmx=268435456. JSON docs/evidence/phase-3-docker-smoke.json. Образ jvm-opt-target:0.1.0, ID sha256:478f394873fb390d8ce0c453abf4846b5ef42c01a89e600e8e3844e224f02b71. Тестовый контейнер удалён после проверки владения. Base JRE закреплён digest в Dockerfile. Kubernetes ещё не проверялся.
Проверены реальные команды: `java -version` — Temurin 21.0.11; `kubectl version --client` — v1.36.1.
`docker version` — FAIL: Docker Desktop Linux Engine pipe отсутствует. Контейнерные проверки не проводились.
`git status --short --branch` — Git существует, master, коммитов нет; два исходных извлечённых текста не отслеживаются.

## Obsidian Sync
Пятнадцать заметок; добавлена 13_Prometheus_API_и_качество_данных. MOC и библиография синхронизированы. В thesis рабочие 00,01,02,03,06; эмпирическая глава и итоговое заключение ещё не написаны.

## Next Immediate Action
Закрепить phase 4.3 commit после проверки новых wiki links. Реализовать telemetry.py с per-pod coverage, исходной freshness и явными event counters из Kubernetes; не превращать отсутствие series в ноль. Для GC histogram включить JVM pause buckets в Java properties и проверить сборку. Затем isolated kind cluster/Helm. Официальные версии проверены GitHub API: kind v0.33.0, Helm v3.22.1; бинарники ещё не скачаны. Docker работает; existing minikube context не доказывает живой кластер. Клиент kubectl v1.36.1. Все новые CLI/infra изменения нужно тестировать и фиксировать, а не оставлять как описания.

## Объём обязательств
Полное задание: `C:/Users/User/.codex/attachments/92f4ebbd-b94e-4873-8a5c-e915ba693418/pasted-text-1.txt`.
Система должна включать Java 21 target-service, online Bayesian optimizer с гибридными метаэвристиками, генератор нагрузки, реальную интеграцию Prometheus/Kubernetes, requests/limits/QoS/RBAC/VPA/in-place resize, тесты, академические главы и подробную связанную базу Obsidian. Фаза 0 не является завершением цели.
