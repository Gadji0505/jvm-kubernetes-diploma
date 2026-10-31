---
tags: [experiments, kubernetes, recovery, journal, reproducibility]
aliases: [Как пакет из20запусков связан с реальным rollout]
status: protocol-tested-live-pair-pending
created: 2026-10-31
---

# Пакет исследования и оператор свежей JVM

Связи: [[83_Явная_политика_и_допуск_к_измерению]], [[82_Контракт_серии_и_проверка_инициализации]], [[73_Единый_исполнитель_и_execution_seal]], [[81_CPU_limit_и_эргономика_JVM]].

## Пакет — не разрешение на запуск

`analysis/study_bundle.py:load_slots` читает все44entries подготовленного ZIP без распаковки в файловую систему. Проверяются точный набор имён, отсутствие дубликатов/encryption, compressed/expanded size limits,43input SHA и внешние producer/protocol/base-policy/inventory/quota bindings. JSON с повторяющимися ключами или NaN/Infinity отклоняется.

Каждая policy заново строится из исходной через `prepare_cpu_followup.configuration`, а каждый manifest — production renderer. Канонические JSON сравниваются целиком, чтобы boolean `true` не был принят за числовую единицу. Даже пересчёт внутренних SHA не позволяет незаметно изменить treatment, порядок, seed или image. `contract` связывает20упорядоченных sessions и общий archive SHA с новым StudyExecutionLedger. Унаследованный Slot является только DTO: старый30-slot parser не вызывается.

> [!theory]
> Хеш отвечает на вопрос «те же ли это байты», а реконструкция — «те ли это экспериментальные условия». Подменив policy и пересчитав SHA в index, можно пройти простое сравнение хешей. Поэтому нужны обе проверки и внешний execution seal.

$$H(file_i)=index_i\quad\land\quad C(policy_i)=C(build(base,run_i)),$$

где $C$ — каноническое JSON-представление. Вторая часть проверяет смысл policy относительно зафиксированного плана, а не доверяет её собственному описанию.

## Оператор одной смены JVM

В `analysis/study_operator.py` функция `validate_preflight` заново вычисляет результат из raw captures, проверяет SHA обеих использованных policies и точное совпадение summary. Переписать PASS_MAINTENANCE_ONLY в PASS нельзя. У captured preflight и операции могут быть разные policies: например, состояние192MiB проверено по policy192, а следующая операция должна вернуть128MiB. Для этого `run_operation` принимает отдельный preflight_policy_path и сохраняет все input hashes.

`run_operation` требует новые workspace journal/report, отклоняет пересечение путей и неправильный study ID, проверяет freshness, затем резервирует durable journal с source bindings. Token и CA временные; cleanup находится в finally. Повтор после частичного выполнения не является новой операцией: существующие артефакты требуют явного recovery.

`operate` получает production KubernetesLease. Повторное чтение inventory выполняется через asyncio.to_thread, чтобы блокирующие kubectl calls не задерживали renewal. После проверки отсутствия writers вызывается `initialize_checked` с production RolloutActuator.

> [!code]
> `initialize_checked` сначала использует recover, затем под Lease сопоставляет Deployment UID/generation и все Pod/container/JVM identities с preflight. Проверяется lag0..60s. Durable research_baseline_initialization содержит actual before, desired, SHA policy/preflight и study. После apply повторно сравнивается before, проверяются новые identities и restart/OOM0. Затем accept и повторная проверка когорты. Любая ошибка после apply вызывает production rollback; ready event отсутствует при неудаче.

Lease — кооперативная координация. Он не запрещает внешнему администратору менять объекты; для этого остаются UID/resourceVersion CAS, повторные snapshots и отказ при несовпадении.

## Адаптер пары192→128

`analysis/study_initialize.py:initialize_pair` проверяет active initialization_requested, отсутствие fault, точное совпадение study contract/archive/session и начальный config. Затем создаёт новый exclusive evidence directory и обе operator policies из выбранного serialized slot. На обоих шагах используется CPU limit этого treatment.

```mermaid
sequenceDiagram
    participant W as Host WAL
    participant P as Pair adapter
    participant O as Production Lease / Rollout
    participant R as Explicit preflight
    W->>P: initialization_requested + frozen slot
    P->>R: maintenance capture initial state
    P->>O: heap192 + selected CPU limit
    P->>R: clean192 cohort / kernel proof
    P->>O: heap128 + same CPU limit
    P->>R: clean128 cohort / kernel proof
    P->>P: reports + journals + policy SHA audit
    P->>W: initialization_ready + whole-proof SHA
```

Helper logs создаются exclusive, subprocess получает явные UTF8/PYTHONPATH/BLAS settings. После каждого rollout after-preflight должен показывать ту же принятую когорту. В конце вызывается независимый verify_initialization, сохраняется proof с file hashes и binding SHA; только после проверки lag записывается initialization_ready. Driver обязан заранее проверить seal/capacity, а после неудачи зафиксировать fault и остановиться. Partial directory не переигрывается автоматически.

## Что проверено и что ещё не доказано

19targeted tests PASS5.032s:4operator unit,6stateful loopback HTTP,5bundle tests и4pre-mutation guards pair adapter. HTTP тесты используют настоящий локальный клиент/сервер и production Lease/Rollout/CAS; состояние Kubernetes моделирует явно обозначенный fixture. Проверены fresh rollout, accepted durable state, отказ при подмене JVM/истёкшем preflight, запрет restarted measurement и OOM rollback. Это **не live2000m rollout**. Unit tests также повторно проверяют настоящий maintenance capture и отклоняют подделанный PASS.

Положительный полный live путь initialize_pair ещё не выполнен. Его отрицательные gates не доказывают успех двух реальных rollout. До первого measured Job остаются execution driver/seal, capacity/archive/rehydration и prospective counters/age capture. Основные comparisons/ablations/drift/validation этим не заменяются.

Итоговая регрессия:320unit PASS52.600s,29HTTP integration PASS26.932s, strict0errors/0warnings. Повторная проверка кластера сохранила те же55terminal Job UID и два исходных target Pod UID с restartCount1/CPU limit1000m. Все95файлов прежнего execution seal остались byte-identical. Source/log hashes и границы вывода сохранены в `docs/evidence/phase-7-study-operator-regression.json`; связанные console logs сохраняются Git без преобразования CRLF.

> [!exam]
> **Почему после60s нельзя использовать старый успешный preflight?** Он описывает прошлое состояние среды; за время ожидания могли измениться процессы или controllers. Следует получить новое доказательство, сохранив старую попытку. Успешность старого JSON сама по себе не разрешает новое измерение.

> [!exam]
> **Почему19зелёных tests ещё не означают завершённую серию?** Они проверяют код, протокол и metadata gates. Ни один из них не создаёт результаты20запусков на реальном кластере. Такие результаты появятся только после фактических Job UID receipts, terminal state, экспорта и независимого аудита.
