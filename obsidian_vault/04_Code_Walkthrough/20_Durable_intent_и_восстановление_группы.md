---
tags: [kubernetes, actuator, rollback, recovery, walkthrough]
aliases: [Устойчивый актуатор ресурсов]
status: cohort-live-verified
created: 2026-10-19
---
# Durable intent и восстановление группы

Связи: [[19_Lease_CAS_и_реальный_resize]], [[18_Runtime_Kubernetes_и_свежесть]], [[09_Журнал_и_восстановление]], [[14_Процесс_JVM_и_испытание]], [[05_Вопросы_защиты]].

> [!theory]
> finally помогает при обычном исключении, но не выполняется при завершении процесса через os._exit или при аварии питания. Поэтому предыдущая безопасная конфигурация должна существовать вне памяти процесса до первой мутации. Локальный журнал сохраняет порядок действий, а аннотация Deployment позволяет новому процессу восстановить намерение даже с новым локальным журналом.

## Две формы сохранения

`ResourceIntent` содержит schema, UUID операции, Deployment UID, начальное generation, fingerprint spec, trial, holder, состояние, previous/candidate конфигурации, исходный cohort Pod/container/JVM и restart counts. JSON хранится в `research.jvm-opt/resource-intent` самого Deployment. Это metadata, а не аннотация spec.template.metadata: шаблон Pod не меняется.

Журнал перед записью intent и каждым Pod PATCH выполняет append с fsync. Если процесс прекращается после записи намерения и до изменения ресурсов, rollback предыдущей конфигурации идемпотентен. Если прекращается после изменения части подов, намерение содержит обе допустимые ресурсные конфигурации и позволяет вернуть всю owned группу.

```mermaid
stateDiagram-v2
    [*] --> applying: fsynced begin и durable annotation
    applying --> applied: каждый Pod status.resources подтверждён
    applied --> accepted: caller принял испытание с исходным cohort
    applying --> rolling_back: ошибка или recover pending
    applied --> rolling_back: SLO reject или recover pending
    accepted --> rolling_back: явный rollback
    rolling_back --> rolled_back: фактическая previous configuration
    accepted --> accepted: reconcile нового Pod
    rolled_back --> rolled_back: reconcile безопасного состояния
```

`applied` означает только завершение применения. Оно не равно соблюдению SLO: решение принимает будущий online controller по настоящему окну измерений. Новый процесс всегда откатывает applying/applied/rolling_back. Для accepted/rolled_back он согласует новые Pod с соответствующей эффективной конфигурацией.

## Generation и fingerprint

В Kubernetes Deployment меняет generation также при обновлении собственных annotations. Причина — копирование annotations в ReplicaSet. Это не обязательно создаёт новый ReplicaSet и не означает Pod rollout.

На живом стенде before generation=6, после applying/applied annotations generation=8, но идентичности Pod/container/JVM при resize сохранились. Поэтому требование generation_after=initial_generation сделало бы корректный актуатор неработоспособным.

Привязка намерения:

$$B=(UID,\ H(\operatorname{canonicalJSON}(Deployment.spec))).$$

UID защищает от удаления и создания одноимённого Deployment. Hash проверяет неизменность replicas, template, стратегии и остальных полей spec. Изменение масштаба или JVM template извне блокирует старую операцию. Hash не является подписью и не защищает от администратора, сознательно переписавшего весь intent; граница доверия — ограниченный RBAC и выделенный namespace.

Внутри измерительного окна generation всё ещё проверяется RuntimeWindow: никаких изменений конфигурации во время оценки быть не должно. Изменения intent до начала измерения и после него учитываются отдельно.

## Разбор actuation.py

Строки относятся к текущему checkpoint; символы остаются ориентиром после последующих изменений.

| Участок | Что делает и почему |
|---|---|
| resources_for | Переводит MiB в bytes и создаёт четыре явно типизированных request/limit |
| configuration_of | Требует applied=desired и однородность всей группы; не принимает неодинаково применённый кандидат как исходную конфигурацию |
| ResizePolicy | Задаёт deadline, poll interval и явный native reserve; reserve — исследовательская политика, не универсальная константа JVM |
| ResourceIntent | Проверяет UUID, schema, состояние, целые параметры, одинаковые heap flags previous/candidate и записанный cohort |
| encode/decode | Используют конечный JSON, точную схему и ограничение размера; неизвестная/повреждённая аннотация требует recovery, а не сброса к пустому состоянию |
| _guard | Проверяет resize capability, отсутствие активного VPA и подтверждает владение Lease |
| _deployment/_binding | Читают именованный ресурс и проверяют UID/spec fingerprint |
| _persist | Сначала fsync pending event, затем conditional PATCH аннотаций; неизвестный исход проверяет чтением |
| _snapshot | Повторяет только явно переходные снимки с deadline; повреждённые/чужие данные не скрываются ожиданием |
| _target | Требует namespace/ownership label, отсутствие deletionTimestamp и единственный целевой контейнер |
| _validate_resize | Проверяет native reserve, resize restartPolicy и сохранение QoS с учётом обычных и init containers |
| _same_processes/_check_heap | Разделяют допустимое изменение CPU/resources от недопустимой смены процесса или heap flags |
| _resize | Проверяет owner chain, intent, spec, UID/RV; последовательно меняет owned Pod и сохраняет дополнительные resource keys |
| _wait | Требует фактические containerStatuses.resources, отсутствие pending/in-progress, нужные heap и process invariants |
| apply | Создаёт applying intent; после успеха пишет applied, после ошибки пытается подтверждённый rollback |
| rollback | Сначала durable rolling_back; восстанавливает всю группу; только после проверки пишет rolled_back |
| accept | Проверяет applied и исходные Pod/container/JVM/restart counts; замена процесса не становится успешным старым trial |
| recover | Откатывает незавершённую операцию либо согласует accepted/rolled_back intent с новыми owned Pod |

> [!code]
> Применение сохраняет дополнительные ключи resources, например ephemeral-storage. Оно не заменяет весь resource dict только CPU/памятью. Индекс контейнера определяется по имени. Каждый PATCH содержит UID/resourceVersion tests. Перед каждым Pod проверяются актуальные Deployment spec и operation intent.

QoS нельзя изменять через in-place resize. Например, переход Burstable → Guaranteed требует отдельного rollout. Если для изменяемого ресурса задан RestartContainer, актуатор возвращает RolloutRequired. То же относится к изменению Xms/Xmx и отсутствию pods/resize API. Сам rollout в этом checkpoint ещё не реализован.

## Почему rollback читает неготовые Pod

Измерение требует Ready. Восстановление после ошибочного лимита не должно ждать, пока приложение само станет здоровым. `RuntimeReader.cohort(require_ready=False)` проверяет Deployment → ReplicaSet → Pod и количество экземпляров, но позволяет актуатору вернуть ресурсы неготового контейнера. После PATCH возврат считается завершённым только по готовому снимку и status.resources.

Terminating Pod, ещё видимый в списке, и несовпавшая во время перехода cardinality дают KubernetesTransition. Ожидание ограничено. Чужой owner или повреждённые поля дают ошибку данных. Это разделение не разрешает включать переходное состояние в Measurement.

## Конфликт версии и неизвестный исход

При явном 409/422 на записи intent актуатор читает объект заново. Повтор допустим, только если изменился resourceVersion, UID/spec остались прежними и старый intent всё ещё совпадает с ожидаемым. Формируется новый PATCH с новыми test; число попыток ограничено тремя.

При transport failure/5xx правило другое: исход неизвестен. Проверяется, появился ли именно ожидаемый intent или desired resources на том же UID. Слепого повторного PATCH нет. Если подтверждение невозможно, нужен recovery.

На настоящем кластере при первой попытке после удаления Pod ReplicaSet/Deployment controller обновил статус между GET и rollback PATCH. API отклонил stale RV; verifier завершился FAIL. После исправления выполняется bounded re-read. Исторический failed run 4f7d05ea016b сохранён; отдельный restore 8a3c033bf625 подтвердил возврат ресурсов.

## Подтверждённый live сценарий

Run 589e10e7cde8, прямой TLS API, ограниченный optimizer ServiceAccount:

1. Оба Pod: CPU request/limit 500/1000m → 600/1100m; memory request/limit 512/1024MiB → 576/1152MiB. Heap flags и процессы при этом не менялись. Kernel observer подтвердил cpu.max/cpu.weight/memory.max.
2. Caller пометил конфигурацию accepted. Независимый operator fault injector удалил один конкретный owned Pod; ограниченному актуатору право delete не выдавалось.
3. Новый Pod появился из прежнего Deployment template с исходными ресурсами. Перед reconcile группа была неоднородной: один Pod уже 600m/1152MiB, новый — 500m/1024MiB.
4. recover для accepted intent применил кандидат к новому Pod. Затем явный rollback вернул оба Pod к исходным ресурсам.
5. Дочерний процесс применил новый кандидат и завершился через os._exit(23) без finally, release и rollback. Durable state остался applied.
6. Новый holder наблюдал неизменную Lease с duration=30s и margin=2s. После takeover он использовал новый локальный Journal и Deployment intent, вернул baseline и записал rolled_back. Измеренное время recovery с ожиданием Lease — около 33.38s.

Это настоящий процессный сбой после apply, а не имитация исключением. Сбой питания/потеря диска в этом опыте не моделировались. Гарантия fsync также зависит от свойств файловой системы и хранения.

## Реальный partial failure

Run 9a2bdd7996d4: namespace quota requests.cpu=4. Для двух Pod выбран request=2100m, limit=2500m. Первый resize допустим, так как сумма с прежним вторым Pod равна 2600m. Второй сделал бы сумму 4200m и получил настоящий HTTP 403 от ResourceQuota. Журнал содержит намерения для обоих Pod и подтверждение первого изменения. Актуатор восстановил предыдущую конфигурацию всей группы, сохранив identities и restart counts.

$$2100+500=2600\le4000,\qquad2100+2100=4200>4000.$$

Этот опыт проверяет отказ admission и rollback. Он не является поиском оптимальной конфигурации и не доказывает, что request 2100m нужен приложению.

> [!exam]
> Можно ли утверждать, что accepted ресурсы навсегда сохранены в шаблоне? Нет. Пока действует Pod-only режим с durable reconciliation. Новый Pod сначала наследует прежний template. Принятую конфигурацию нужно отдельно закрепить в template и учитывать rollout. Этот механизм — следующая задача.

> [!exam]
> Что будет при потере Lease или появлении активного VPA посреди apply? Актуатор не перезаписывает ресурсы от имени утратившего разрешение writer. Durable intent остаётся для recovery после разрешения конфликта. Обещать безусловный автоматический откат вопреки другому владельцу было бы небезопасно.

Полный suite checkpoint: 80 unit + 50 real loopback HTTP integration tests, strict Pyright 0 errors. Из них 12 новых actuator tests проверяют положительные переходы, частичный отказ, NotReady/Infeasible, чужое изменение spec, CAS reread, неизвестную запись, замену процесса, VPA/Lease conflict и новый процесс/журнал.

После всех fault scenarios повторно проверена связка RuntimeReader → load generator → TelemetryCollector → настоящий Prometheus: run3729ec391db5, 800/800 requests, 9/9 complete points, coverage=1, max source age=5.67s, неизменный cohort в измерительном окне. Wrapper-owned forwards завершены. Это функциональная проверка через port-forward, не сравнительное исследование оптимизаторов.

Источники: [Deployment PrepareForUpdate v1.36.4](https://github.com/kubernetes/kubernetes/blob/v1.36.4/pkg/registry/apps/deployment/strategy.go), [Pod resize](https://kubernetes.io/docs/tasks/configure-pod-container/resize-container-resources/), ADR0003 в docs/adr.
