---
tags: [architecture, typing, protocol, recovery, code]
aliases: [Почему controller не должен зависеть от GP]
status: regression-verified
created: 2026-10-21
---

# Контракт оптимизатора и safety controller

Ниже описан checkpoint e7cbeaf. Следующий шаг уже реализует конкретный DirectOptimizer: [[44_Durable_direct_поиск_и_физический_бюджет]]. Его CLI configuration и cluster trials остаются отдельными незавершёнными задачами.

Связи: [[42_Поиск_с_ожиданием_реальных_оценок]], [[27_Замкнутый_контроллер_и_границы_пробы]], [[26_Журнал_решений_контроллера]], [[30_CLI_конфигурация_и_возобновление]], [[41_OOM_в_Kubernetes_и_родительская_cgroup]].

## Что уже реализовано

`src/optimizer-engine/jvm_optimizer/optimizer.py` объявляет structural `TrialOptimizer` Protocol. `TrialLedger` и `OnlineController` используют этот тип вместо конкретного OnlineOptimizer. Существующий BO предоставляет требуемые операции без наследования от нового runtime base class. Это разделение зависимости, а не реализация direct strategy.

Protocol содержит только объявления типов методов и свойств. Ellipsis в таком объявлении не является заглушкой измерения или алгоритма: Protocol не создаёт кандидатов и не подменяет конкретный исполняемый код. Реальный OnlineOptimizer по-прежнему выполняет ask/tell/fail; controller по-прежнему выполняет API/traffic/telemetry/rollback. DirectOptimizer ещё должен быть написан и проверен.

> [!theory]
> Выбор следующей конфигурации и безопасное выполнение этой конфигурации — разные обязанности. Если каждый алгоритм напишет собственный rollout/rollback loop, различия в безопасности и измерениях смешаются с различиями поиска. Общий контракт позволяет сравнивать выбор кандидатов при общем физическом протоколе.

## Поля контракта

| Элемент | Для чего читает controller/ledger |
|---|---|
|space|Глобальные допустимые ресурсы, ограничения и локальная region|
|slo, policy|Одинаковая оценка реального Measurement и решение о принятии|
|pending|Единственная ещё не разрешённая модельная проба|
|observations|Сверка уже записанных реальных результатов с trial decisions|
|failed_trials|Сверка явных failures, а не фиктивных numeric observations|
|binding_options|Настройки алгоритма для immutable environment binding|
|epoch_for(context)|Проверка необходимости новой калибровки в контексте|
|ask(context, baseline, region)|Предложение кандидата с durable identity|
|tell(trial_id, measurement)|Разрешение pending настоящим измерением|
|fail(trial_id, reason)|Разрешение pending явной ошибкой без Measurement|

Свойства Protocol объявлены read-only для caller. Это правило статической типизации, а не механизм защиты памяти: у конкретного BO внутри остаются свои списки состояния. Sequence в контракте позволяет их читать, не требуя от controller владения конкретной list implementation. Корректность истории дополнительно проверяет TrialLedger.

## Binding и совместимость

У BO новая `binding_options` каждый раз возвращает detached словарь с прежними ключами online_options/gp. `asdict` не отдаёт ссылку на mutable вложенный descriptor. Тест изменяет seed/search budget/gp и добавляет foreign deployment_uid во внешнем словаре; исходный header/policy/последующий ask и reopened pending не меняются.

Controller сначала создаёт собственный binding workload/UID/images/runtime/traffic/window. Затем читает algorithm options. Пересечение ключей запрещено до объединения:

$$K_{algorithm}\cap K_{environment}=\varnothing.$$

Иначе расширение стратегии могло бы перекрыть сведения о том, какую среду проверили. Новый HTTP test использует adversarial subclass настоящего BO с настоящим Journal: дополнительный deployment_uid приводит к ValueError, target writes и workload requests остаются неизменными. Это negative extension-boundary fixture, не production surrogate вместо реального алгоритма.

```mermaid
flowchart TD
    BO[Concrete OnlineOptimizer] --> P[TrialOptimizer contract]
    D[Future durable direct implementation] -.-> P
    P --> L[TrialLedger: proposal/result consistency]
    P --> C[Shared OnlineController]
    C --> K[Kubernetes apply and rollback]
    C --> M[Real HTTP and Prometheus window]
    M --> L
```

> [!code]
> `controller._workload_binding` больше не читает model.options/model.gp_parameters напрямую. Он объединяет detached policy descriptor с собственным binding после проверки конфликтов. Методы TrialLedger изменили тип аргумента, но сохранили сверку идентичных proposals/measurements/failures и последовательность model resolution перед terminal fsync.

Сохранились BO policy keys и model journal policy fingerprint. Полный runtime binding при новом source всё равно меняется: EngineRuntime включает source digest. Поэтому этот рефакторинг не разрешает продолжить old online-6-5a новым image как будто runtime тот же. Новая direct configuration также не должна менять canonicalization schema1; это отдельно зафиксировано в ADR0012.

## Реальные проверки этого шага

154unit PASS; strict Pyright0;5целевых HTTP/CLI tests PASS25.720s. Они охватывают запрещённое перекрытие binding, baseline→initial→Bayesian реальные loopback HTTP measurements, reopening durable acceptance, interrupted-trial rollback и отдельный CLI new/resume/recover child process. Метрики protocol fixtures явно синтетические; это не новые JVM результаты.

На предыдущем checkpoint3b81639 полный набор121HTTP tests прошёл за220.148s; в текущем шаге выполнены целевые проверки области изменения, а не полный122test rerun. Новый HTTP test увеличивает общий discoverable набор на1. До actual direct E2E/сравнений эти тесты не доказывают полноту нового метода. Логи: phase-7-optimizer-contract-unit.txt, phase-7-optimizer-contract-types.txt, phase-7-optimizer-contract-http.txt.

> [!exam]
> **Наличие интерфейса означает поддержку любого алгоритма?** Нет. Нужна конкретная реализация с корректными journal replay, failure semantics и бюджетоучётом, затем её испытание через общий controller. Сейчас контракт исполняется реальным BO, а direct implementation — следующая задача.

> [!exam]
> **Почему не оставить controller зависимым от GP и добавить if PSO?** Тогда физический protocol будет зависеть от внутренних моделей и множества специальных веток. Контракт содержит только то, что необходимо для идентичности, принятия и восстановления trial; GP остаётся внутри BO.
