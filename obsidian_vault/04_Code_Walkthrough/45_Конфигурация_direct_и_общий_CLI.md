---
tags: [configuration, cli, reproducibility, recovery, code]
aliases: [Как выбрать PSO в запуске оптимизатора]
status: regression-verified
created: 2026-10-21
---

# Конфигурация direct и общий CLI

Связи: [[44_Durable_direct_поиск_и_физический_бюджет]], [[43_Контракт_оптимизатора_и_safety_controller]], [[30_CLI_конфигурация_и_возобновление]], [[31_Linux_runner_и_идентичность_образа]], [[26_Журнал_решений_контроллера]], [[36_Авария_оптимизатора_и_штатная_остановка]].

## Два формата, один физический протокол

Schema1 RunConfiguration продолжает выбирать BO. Schema2 DirectRunConfiguration содержит ровно schema=2, execution и strategy. Execution — тот же валидируемый RunConfiguration schema1; strategy — DirectOptions с method static/random/pso/bfo/hybrid, declared total_trials, seed и численными параметрами поиска. Полный исполняемый пример лежит в `infra/optimizer/direct-example.json`.

Внутренние online/gp поля execution сохранены ради композиции существующего формата. Direct factory их не использует и не создаёт GP; algorithm binding содержит direct_options. Остальные execution fields задают общие space/SLO/objective/API/traffic/controller параметры. Даже изменение неактивного поля сохранённого документа запрещает resume: configuration snapshot фиксируется целиком.

> [!theory]
> Воспроизводимость требует фиксировать смысл настроек. Добавление default поля в dataclass изменяет canonical JSON старых документов, хотя пользователь ничего не редактировал. Отдельная envelope позволяет расширить формат, сохранив прежний контракт и хеш schema1.

До изменения кода зафиксирован canonical SHA-256 прежнего example: `a153732ca7be1cbcc65507cee5d08a55114e8e1433266a2bde8d01d44fbcf78b`. Unit test сравнивает именно эту строку с результатом нового parser, а не два вызова одной изменённой функции. Factory также проверен на старом реальном nine-attempt export: сохранились5observations/4failures и все raw hashes.

## Что означает budget

Есть immutable campaign budget $B$ и requested total schedule $S$ отдельного invocation:

$$N_{recorded}\le S\le B,\qquad N_{new}=S-N_{recorded}.$$

При pending сначала выполняется recovery; его завершённая попытка остаётся в N_recorded. B включает baseline, failure и repeats. PSO inertia и BFO step зависят от оставшегося численного бюджета; поэтому увеличение B — новый эксперимент, а не безобидное продление старого процесса.

New direct без --trials/--scales использует B. New --trials2 при B5 выполняет2попытки. Resume без override сохраняет2 и не запускает нагрузку; resume --trials5 добавляет3, а не5. Recover не использует schedule и не запускает новые окна. Schema1 BO сохраняет прежнее поведение общего invocation budget и default10; acquisition evaluations и физические attempts различаются.

> [!code]
> `validate_trial_budget(document,total)` выполняется в execute до создания state directory и API clients для явных CLI schedules. `_schedule` читает прежний non-recover schedule либо выбирает declared B. Snapshot/hash используют полный document, а Kubernetes/traffic получают execution_configuration(document). `make_optimizer` выбирает конкретный класс без динамических imports из JSON.

## Строгий parser

Сначала parse_configuration проверяет размер, декодирует JSON с запретом duplicate keys и nonfinite constants, затем выбирает schema1/2 только при точном int. `_decode` знает закрытый список dataclasses и объявленные типы каждого поля. Bool не допускается вместо int, seed='17' не превращается в17, unknown method/поле не игнорируется. Недопустимая nested schema2 внутри execution отвергается. Normalized defaults сохраняются в snapshot явно.

Cast к object в runtime isinstance проверке envelope не меняет исполняемый объект. Он сообщает strict checker, что здесь проверяется потенциально ошибочный вызов typed constructor из нетипизированного кода. Ошибочная структура не скрывается через отключение проверки типов.

```mermaid
flowchart TD
    JSON[Bounded strict JSON] --> S{schema}
    S -->|1| BO[RunConfiguration]
    S -->|2| D[DirectRunConfiguration]
    D --> E[Validated schema1 execution]
    D --> O[DirectOptions and immutable B]
    BO --> F[make_optimizer]
    O --> F
    F --> M[Concrete BO or DirectOptimizer]
    E --> C[Shared OnlineController]
    M --> C
    C --> J[Same physical journals and recovery]
```

## Карта кода и реальные процессы

| Файл / метод | Ответственность |
|---|---|
|configuration.py RunConfiguration|Неизменённый schema1 contract/defaults|
|DirectRunConfiguration|Внешняя immutable envelope, canonical full document|
|execution_configuration|Извлечение общей runtime policy без потери snapshot|
|validate_trial_budget|Положительный int и запрет S>B для direct|
|make_optimizer|Конкретный constructor BO/direct с теми же space/SLO/objective|
|parse_configuration /_decode|Schema dispatch и закрытая рекурсивная валидация|
|cli.py _schedule|Полный requested schedule, default B, сохранённый partial prefix|
|execute|Snapshot сравнение, recovery, новые attempts, общий controller|
|render_optimizer_job.py render|Namespace из execution, весь document в ConfigMap|
|verify_online_session.py|Concrete replay плюс независимый raw audit и pinned runtime evidence|
|verify_crashed_session.py|Проверка реального pending gap без fabricated result|

173unit PASS6.540s/strict Pyright0. Восемь новых HTTP CLI tests PASS97.124s: используются настоящие дочерние интерпретаторы, реальные fsync/locks и loopback HTTP clients, а API/метрики — объявленные protocol fixtures. Каждый из5методов проходит check → partial new → resume без нагрузки → remaining trials → recover без нагрузки. Отдельно проверены default B, отказ при смене seed, превышение бюджета до создания state, kill child во время actual warmup и восстановление новым holder. Совместный старый BO/новый direct CLI набор:11tests PASS117.620s. Полный138HTTP discover после этого изменения не запускался: проверена затронутая parser/factory/CLI область, предыдущий полный130run относится к checkpoint38463c7.

> [!exam]
> **Почему check не доказывает готовность к запуску в Kubernetes?** Он проверяет JSON и локальный runtime без сети. Для кластерного выполнения необходимы доступные Service/API/Prometheus, actual baseline, новый совместимый image и physical trial evidence. Старый phase6 image не поддерживает новый код.

> [!exam]
> **Можно взять runtime из проверяемого журнала как эталон?** Это круговая проверка. Для direct audit требуется отдельный --runtime-evidence от закреплённого runner check. Сравниваются actual execution binding и этот внешний ожидаемый descriptor, затем отдельно проверяются raw данные и модельная история.

> [!exam]
> **Почему повторный resume не добавляет B новых проб?** CLI принимает общий schedule, а ledger уже знает его выполненный prefix. Иначе каждый перезапуск давал бы дополнительные попытки и делал сравнение алгоритмов неравным.
