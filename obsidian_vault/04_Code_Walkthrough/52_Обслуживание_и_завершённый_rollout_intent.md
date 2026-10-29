---
tags: [kubernetes, recovery, safety, code, experiments]
aliases: [Почему rollout restart остановил новую сессию]
status: live-maintenance-verified-hybrid-running
created: 2026-10-29
---

# Обслуживание и завершённый rollout intent

Связи: [[51_Физический_BFO_и_проверка_хемотаксиса]], [[45_Конфигурация_direct_и_общий_CLI]], [[43_Контракт_оптимизатора_и_safety_controller]], [[44_Durable_direct_поиск_и_физический_бюджет]].

## Реальная ошибка перед экспериментом

После перезапуска Docker target Pods имели restartCount1. Для нового функционального эксперимента hybrid выполнен явный maintenance rollout с прежними ресурсами и образом. Изменился только `spec.template.metadata.annotations[kubectl.kubernetes.io/restartedAt]`. UID Deployment сохранился; две новые JVM готовы, restartCount0, JAR/ресурсы/kernel проверены.

Но Deployment ещё хранил terminal rolled_back intent последней BFO-попытки. Его rollback_spec не включал новый restartedAt. Поэтому Job `jvm-optimizer-direct-hybrid-7-0e`, UID b6f11631-0f86-4936-b05f-6f373f398de7, завершился с `RecoveryRequired: Deployment spec/UID changed outside rollout intent` до первого proposal. Это ошибка процедуры обслуживания и корректный safety stop, не неудачная оценка алгоритма.

> [!theory]
> Совпадение Xmx/CPU/RAM не означает совпадение всего Deployment. Спецификация содержит образ, probes, окружение, security context и метаданные Pod template. Защита использует хеш канонического представления всей spec; исключение для любых «безобидных аннотаций» ослабило бы этот контракт.

$$H(S)=\operatorname{SHA256}(\operatorname{canonicalJSON}(S)).$$

До обслуживания $H(S)=H(S_{rollback})$. После добавления restartedAt равенство нарушилось. Это не криптографическая коллизия и не изменение самой функции хеширования.

## Почему история не удаляется

Сессия уже сохранила binding с обслуженной spec: normalized_spec нормализует только шесть управляемых параметров и оставляет остальные поля. Поэтому простое удаление restartedAt также нарушило бы binding этой сессии. Нельзя пересоздавать её model/trials журналы и выдавать последующий запуск за непрерывную историю.

Первоначальные семь файлов (7556bytes) экспортированы readonly в `docs/evidence/phase-7-direct-hybrid-initial-failure`. Operations содержит только cli_session_started/error; model и trials содержат только headers; requests отсутствует. Проверка всех export hashes и трёх hash chains включена в unit tests. Никаких performance результатов этот запуск не дал.

## Явное архивирование завершённого intent

Для этого конкретного обслуживания добавлен `scripts/retire_completed_maintenance_intent.py`. Он сохраняет исходный intent и live Deployment в новом архиве, затем удаляет только завершённую metadata-аннотацию. Spec, её restartedAt и журналы кампании остаются неизменны.

> [!code]
> `plan`: проверяет UID, неизменность encoded intent, terminal state accepted/rolled_back, отсутствие resource intent, совпадение before-spec с durable terminal spec и единственное изменение restartedAt. `main`: проверяет terminal Jobs/Pods и VPAOff, совпадение live-spec с after snapshot, требует явно освобождённый writer Lease; сохраняет PREPARED archive до мутации. `patch`: использует JSON Patch через kubectl с проверяемым return code. После CAS-захвата того же Lease выполняется test UID/resourceVersion/spec/intent и remove metadata annotation. Наконец Lease освобождается только при совпадении UID/holder.

Lease захватывается на60s, единственная Deployment-мутация начинается лишь при затраченных не более15s. Ограниченные transport deadlines оставляют запас относительно expiry. Это кооперативная защита с CAS, а не server-side fencing против произвольного внешнего администратора. Нельзя применять процедуру при pending intent, активном writer, изменении ресурсов/образа/UID или отсутствии проверяемого before snapshot.

Архив `phase-7-hybrid-retired-intent.json` имеет status PREPARED: он описывает сохранённое состояние **до** действия. Отдельный `.result.json` подтверждает фактический PASS и неизменный spec SHA. При ошибке наблюдения следует читать live state и архив; слепой повтор запрещён.

```mermaid
sequenceDiagram
    participant O as Оператор обслуживания
    participant K as Kubernetes
    participant J as Durable journals
    O->>K: restart template annotation
    O->>K: new hybrid Job
    K-->>O: RecoveryRequired до proposal
    O->>J: readonly export исходного отказа
    O->>K: проверить terminal writers и захватить Lease CAS
    O->>K: архивировать и снять только completed intent
    O->>K: освободить Lease
    O->>K: resume Job той же сессии
    K->>J: продолжить существующие hash chains
```

## Проверки и пределы

После обнаружения ошибки `prepare_direct_functional.verify_completed_intents` дополнен проверкой terminal state/UID/spec hash для rollout и resource intents до создания новых campaign files. Regression на реальных snapshots принимает исходную spec, отклоняет обслуженную spec со старым intent и принимает live результат явного архивирования. Итог: шесть целевых тестовPASS, полный unit-набор185PASS11.455s; оба операторских скрипта проверены strict Pyright0errors. Это предотвращение повторения ошибки запуска, не ослабление recovery guard.

Guard tests на реальных before/after snapshots проверяют допустимую restart-only операцию и отклонение pending states, чужого UID, изменённых CPU/intent, неверной durable baseline и отсутствия maintenance change. Негативные случаи меняют только копии файлов в памяти. Строгая типизация оператора:0errors; первоначальный лог ошибок типизации сохранён отдельно.

Фактическая операция прошла под maintenance Lease; после неё повторный preflight подтвердил те же baseline/политику. Resume Job `jvm-optimizer-direct-hybrid-7-0e-resume`, UID b7bc92f8-6969-4634-bf05-96e29c0360e3, начал работу в той же сессии. До terminal export, raw audit и независимой проверки equations результат hybrid не считается доказанным. Во время функционального запуска на host выполнялись unit tests: он не является изолированным сравнительным benchmark.

> [!exam]
> **Почему не разрешить любые внешние аннотации?** Тогда recovery перестал бы строго проверять сохранённую spec. Здесь есть отдельное явное обслуживание с архивом и узкой проверкой допустимого отличия. **Почему failed Job не включён как failed trial?** Он остановился до proposal/измерения; это ошибка инициализации. Она сохраняется в истории и отчёте, но измерение J для неё не выдумывается.
