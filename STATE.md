# Состояние разработки

Дата: 2026-10-19, Europe/Moscow.

## Current Phase & Step
Фаза 3.1–3.4 реализована и проверена Java/JAR/Docker тестами; финальный checkpoint фазы 3. Следом фаза 4.1 — open-loop генератор нагрузки с полным учётом arrivals.

## Completed
Фаза 0: каталоги, сохранённое задание + SHA-256, ROADMAP, README, требования R01–R18, ADR, шесть заметок и валидатор навигации. Коммит `d3d78f4`.
Фаза 1: domain.py, objective.py, политики SLO/quality, Pareto front и 20 доменных тестов. Коммит `5548ba2`.
Фаза 2.1–2.3: surrogate.py, acquisition.py, search.py, 20 дополнительных numerical/search tests и заметка. Коммит `3f94a6a`.
Фаза 2.4–2.5: online.py, journal.py, direct baselines, 61 тест в полном suite, strict Pyright 0 ошибок. Коммит `3fbc52d`.

## Test Status
Последний полный suite: `scripts/test.ps1 -PythonExecutable <bundled Python>`: `Ran 61 tests in 0.805s ... OK`. Лог: docs/evidence/phase-2-complete-tests.txt. Pyright 1.1.407 в strict mode: `0 errors, 0 warnings, 0 informations`; лог docs/evidence/phase-2-types.txt. Для Pyright требуется разрешённый запуск дочернего Python; в sandbox он не находит NumPy, хотя standalone Python работает.
Java: Maven 3.9.15 `-B -ntp -Dmaven.repo.local=<workspace>/.tools/m2 -f src/target-service/pom.xml verify`: BUILD SUCCESS, Tests run: 13, Failures: 0, Errors: 0, Skipped: 0. Лог docs/evidence/phase-3-java-tests.txt.
JAR: `python scripts/smoke_java.py --java <JDK21 java.exe>`: PASS, 32/32 запросов четырёх профилей; реальные counters, Xms=67108864, Xmx=268435456 и G1 GC подтверждены. JSON docs/evidence/phase-3-jar-smoke.json. JAR SHA-256 d81402db7453a87e2a4c67b423eb58c05cb6cc265919ad430babdd9d1252e81a.
Docker: `python scripts/smoke_docker.py`: PASS, 8/8 запросов, UID 999, cgroups v2 memory.max=536870912 и cpu.max=100000/100000, JVM видит 1 CPU, Xmx=268435456. JSON docs/evidence/phase-3-docker-smoke.json. Образ jvm-opt-target:0.1.0, ID sha256:478f394873fb390d8ce0c453abf4846b5ef42c01a89e600e8e3844e224f02b71. Тестовый контейнер удалён после проверки владения. Base JRE закреплён digest в Dockerfile. Kubernetes ещё не проверялся.
Проверены реальные команды: `java -version` — Temurin 21.0.11; `kubectl version --client` — v1.36.1.
`docker version` — FAIL: Docker Desktop Linux Engine pipe отсутствует. Контейнерные проверки не проводились.
`git status --short --branch` — Git существует, master, коммитов нет; два исходных извлечённых текста не отслеживаются.

## Obsidian Sync
Тринадцать заметок; добавлены 10_Профили_нагрузки_и_флаги и 11_Java_сервис_и_метрики. MOC синхронизирован. В thesis созданы содержательные рабочие 00,01,02,03,06; эмпирические результаты и итоговое заключение ещё не написаны.

## Next Immediate Action
Проверить wiki links через scripts/check_foundation.py, сделать checkpoint фазы 3 с Java, Docker и рабочими главами. Затем реализовать src/load-generator/jvm_load и tests: open-loop schedule steady/step/burst/ramp/recovery, bounded concurrency, dropped/failed accounting, полный JSONL latency log, p95/p99, drain и CLI. Проверять сначала математику schedule/percentiles, затем настоящий HTTP target-service. Docker теперь работает (12 CPU, около 7.4 GiB RAM), CLI требует разрешения доступа к named pipe вне sandbox. Существующий kubectl context minikube не является доказательством живого кластера; для проекта создать отдельный kind-кластер.

## Объём обязательств
Полное задание: `C:/Users/User/.codex/attachments/92f4ebbd-b94e-4873-8a5c-e915ba693418/pasted-text-1.txt`.
Система должна включать Java 21 target-service, online Bayesian optimizer с гибридными метаэвристиками, генератор нагрузки, реальную интеграцию Prometheus/Kubernetes, requests/limits/QoS/RBAC/VPA/in-place resize, тесты, академические главы и подробную связанную базу Obsidian. Фаза 0 не является завершением цели.
