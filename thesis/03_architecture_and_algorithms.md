# Архитектура и алгоритмы

## Разделение компонентов

Система разделяется на математический optimizer engine, целевой Java-сервис, генератор нагрузки, сборщик измерений и Kubernetes actuator. Такое разделение позволяет независимо проверять численные формулы, транспортные контракты и фактическое применение параметров. Реализованы численное ядро, Java workload, генератор нагрузки, Prometheus/Kubernetes adapters, durable actuators и мониторинг. Отдельные операции проверены на реальном Kubernetes; полный автоматически замкнутый controller и сравнительная оценка ещё не завершены.

Модуль domain.py задаёт неизменяемые Configuration, LoadContext и Measurement. SearchSpace обеспечивает дискретизацию и ремонт связанных ограничений; ObjectivePolicy и SLO разделяют предпочтения и обязательные условия. Результат Assessment хранит objective, исходные нормированные составляющие, signed constraints, признак достоверности данных и причины отказа.

## Суррогат и поиск

GaussianProcess.fit копирует обучающие входы, стандартизует отклик и оценивает candidate hyperparameters по evidence. Только успешная факторизация меняет состояние модели. GaussianProcess.predict проверяет форму входа, решает систему с Cholesky и возвращает mean/std в единицах исходного отклика. Существенно отрицательная дисперсия является ошибкой вычислений, а не silently clipped результатом.

Search.maximize поддерживает random, PSO, BFO и hybrid. Каждый метод получает одинаковый бюджет score calls и сохраняет исторически лучшее решение. При использовании в BO score является acquisition; run_direct использует тот же поисковый интерфейс с реальным evaluator и отдельным бюджетом физических испытаний. Это позволяет сравнивать стратегии без скрытой разницы количества дорогих измерений.

## Online-протокол

OnlineOptimizer поддерживает одну pending-конфигурацию. Ask либо возвращает её, либо предлагает новую initial/remeasure/bayesian точку. Tell принимает только результат соответствующего trial_id. После достоверного наблюдения обновляются история и detector; модели переобучаются перед следующим Bayesian proposal. Невалидная телеметрия сохраняется для аудита, но не обучает surrogate как числовой результат.

Измерение прежней конфигурации выполняется повторно через remeasure, а не извлекается из кэша. Это сохраняет экспериментальный шум. Контекст сравнивается в логарифмическом пространстве; существенное изменение начинает новую epoch. История для fit ограничена history_size, полный audit trail сохраняется.

## Восстановление и границы гарантий

Journal использует process lock, fsync и SHA-256 hash chain JSONL-записей. Fingerprint политики исключает случайное продолжение истории с другими SLO или границами поиска. После перезапуска восстанавливаются pending trial, observations, failure records и состояние drift detector. Повреждённый или усечённый журнал отвергается с сохранением исходного файла.

Эти механизмы не заменяют распределённый lease и сверку живого кластера. Полный controller должен проверить, какая конфигурация фактически применена, какой pod UID обслуживал запросы и относится ли окно метрик к соответствующему trial. Численные unit-тесты не доказывают выполнение этих условий.

## Применение и восстановление ресурсов

Kubernetes adapter проверяет ownership Deployment → ReplicaSet → Pod и фактические container resources. InPlaceActuator хранит durable resource-intent в Deployment annotation и fsynced журнале; применяет изменения ко всей группе, отслеживает allocated status и при частичном отказе восстанавливает прежнюю фактическую конфигурацию. Изменение Xmx или класса QoS требует отдельного RolloutActuator. При rollout предыдущее accepted Pod-only состояние закрепляется в template; rollback не должен случайно возвращать устаревшие template resources. Серверный dry-run канонизирует resource quantities до записи fingerprint.

Single-writer реализован cooperative Kubernetes Lease с монотонными локальными сроками, heartbeat и UID/resourceVersion-conditional writes. Это не строгий server-side fencing произвольно приостановленного клиента. Ограниченные запросы, проверка Lease перед записью и CAS уменьшают область гонок; потеря полномочий оставляет явный recovery-required outcome. Оба актора разделяют operation lock и не допускают одновременных pending rollout/resource intents.

VPA используется как отдельный baseline. Off позволяет получать рекомендации, а активный update mode блокирует собственные акторы в выделенном namespace. Функциональная проверка Recreate подтвердила реальные eviction/admission и фактически применённые requests. После Off ресурсы существующих Pod сами не возвращаются: maintenance reset условно восстанавливает исходный template, архивирует прежние intents и проверяет новые JVM identities. Наличие рекомендации само по себе не считается применением ресурсов или доказательством оптимальности.

## Наблюдаемость и атрибуция процесса

Micrometer Prometheus и OTLP registry получают один JvmIdentity. Resource service.instance.id и point jvm_run_id совпадают с /configuration; Pod UID передаётся независимо. OTLP использует cumulative counters, явные histogram buckets и секунды. Background sender имеет connect/read budgets1s/2s. Collector0.163.1 ограничивает размер входного запроса и memory/batch, сохраняет исходные timestamps и экспортирует application metrics с префиксом otel_.

Источники различаются jobs target, target-otel и otel-collector. Direct и OTLP counters нельзя складывать как независимые события. Из-за step/batch/scrape данные приходят в разные моменты; проверка требует совпадения реальных Pod/JVM labels и допустимого возраста источника, а не точного равенства мгновенных gauges.

Три Grafana dashboard содержат24панели JVM, Kubernetes resources и telemetry pipeline. Квантили рассчитываются после объединения bucket rates; неопределённые значения не заменяются нулями. Серверные задержки не выдаются за end-to-end SLO. Функциональная проверка сопоставляет фактически загруженные panel expressions с исходниками и выполняет все34PromQL-запроса. Дополнительно страницы отрисованы реальным браузером и просмотрены. Обнаруженная SQLite lock проблема Grafana исправлена WAL/Recreate; это ограничение лабораторного одиночного экземпляра, а не production HA решение.

## Проверка реализованной части

Актуальный regression содержит98Python unit и60HTTP integration tests; strict Pyright завершился без ошибок. Java21 Maven verify выполнил19JUnit/HTTP/OTLP tests без failures/errors/skips, в том числе настоящий protobuf receiver и503/recovery. Local JAR→Collector smoke и Kubernetes transport verification подтверждают реальные workload/GC данные и единую process identity. SHA-256 JAR внутри обоих работающих Pod совпадает с проверенным build artifact.

Логи, raw protocol evidence, Kubernetes events, журналы, manifests и Grafana PNG находятся в docs/evidence. Функциональная готовность отдельных компонентов не доказывает превосходство BO или BFPSO. Автоматический полный цикл, пререгистрированные сравнительные эксперименты, статистические выводы и их ограничения должны быть представлены отдельными проверками и главой результатов.
