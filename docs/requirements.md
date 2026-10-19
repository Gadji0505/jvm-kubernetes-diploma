# Проверяемые требования

| ID | Требование полного задания | Доказательство при завершении |
|---|---|---|
| R01 | Java 21 Spring Boot target-service | JUnit, живой JAR, HTTP и Prometheus endpoint |
| R02 | Настраиваемая CPU/GC/память нагрузка | Профили, ограничения входов, измерения и конкурентные тесты |
| R03 | Online Bayesian Optimization | ask/tell, переобучение GP после каждого окна, журнал |
| R04 | GP, RBF/Matérn, EI/UCB | Численные эталонные тесты среднего, дисперсии, acquisition |
| R05 | Гибридные метаэвристики | PSO/BFO/BFPSO, acquisition search и честные baseline |
| R06 | SLO и многокритериальная цель | Валидатор данных, ограничения, Pareto/веса, тесты |
| R07 | Prometheus API adapter | Проверки схем/ошибок и реальные запросы на стенде |
| R08 | Kubernetes API adapter | Реальное чтение, patch, readiness, rollback, RBAC |
| R09 | Генератор реалистичной нагрузки | Arrival accounting, профили, p95/p99, real HTTP |
| R10 | Kubernetes manifests и Helm | lint/template, server dry-run и успешное развёртывание |
| R11 | requests/limits, QoS, cgroups | Проверенные манифесты, usage/throttling/OOM метрики |
| R12 | VPA и in-place scaling | Отдельный VPA baseline, capability detection, live resize |
| R13 | Prometheus/Grafana/OTel | Реальные series, dashboards JSON, правила и тесты |
| R14 | Тесты всех компонентов | Unit/math/integration/E2E и сохранённые логи |
| R15 | Академические главы 00–06 | Полный текст с первоисточниками и реальными результатами |
| R16 | Глубокая база Obsidian | Пять тематических разделов, frontmatter, backlinks, theory/code/exam |
| R17 | STATE/ROADMAP/Git checkpoints | История коммитов, точная команда последнего теста |
| R18 | Полная верификация без заглушек | Evidence matrix, запуск по README, review и устранённые дефекты |

Пока отсутствие доказательства означает «не завершено». Перечисление артефакта в плане не является реализацией. Статус реализации хранится в STATE, а в финальном аудите для каждого ID приводится конкретный путь/команда/результат.
