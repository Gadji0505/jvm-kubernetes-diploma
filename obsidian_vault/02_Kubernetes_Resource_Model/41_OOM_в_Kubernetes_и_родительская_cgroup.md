---
tags: [kubernetes, cgroups, oom, recovery, experiment]
aliases: [Групповой OOM и восстановление]
status: cluster-verified
created: 2026-10-21
---

# OOM в Kubernetes и родительская cgroup

Связи: [[32_OOM_без_рестарта_JVM]], [[33_Счётчики_OOM_и_durable_safety]], [[37_Prometheus_outage_и_лимит_ошибок]], [[40_Явный_reset_и_новый_baseline]], [[28_Service_и_причинность_измерения]].

## Зачем отдельная проверка Kubernetes

Прежний Docker child OOM сохранял main JVM при memory.oom.group0. На настоящем Kubernetes target memory.oom.group1, swap limit0. После группового убийства исчезает main process, его cgroup/counters могут быть удалены, Kubelet создаёт новую JVM, а Service endpoints меняются. Counter0 на новом процессе не отменяет предыдущую аварию.

Воздействие trial9 выполнил операторский helper. У оптимизатора не появились pods/exec или node permissions. Проверены Job/Pod/ReplicaSet/Deployment UID chain, pinned image, actual JAR SHA, CRI labels/PID и node cgroup с PodUID/containerID. В один контейнер во время настоящего warmup staged отдельный Java class; основной JAR не изменён.

Child создаёт direct buffers блоками16MiB, касается страниц, выставляет oom_score_adj1000 и ограничен максимумом2048MiB. Main container memory limit1280MiB и swap0 прочитаны до воздействия; доступная память Docker VM превышала limit+512MiB. Последнее сообщение touchedMiB1024 — payload, не точное total memory peak.

## Физические результаты

Watcher успел сохранить исходную cgroup до её удаления:

| Поле memory.events.local | До | После |
|---|---:|---:|
|max|0|0|
|oom|0|0|
|oom_kill|0|3|
|oom_group_kill|0|1|

Отдельный CRI inspect именно старого containerID подтвердил CONTAINER_EXITED, exitCode137, reasonOOMKilled. Child exec также завершился137. Сам137 не доказывает OOM: прежний намеренный SIGKILL optimizer имел такой же код. Здесь совпали kernel victims/group events и причина остановки конкретной main JVM.

$$\Delta K=K_{after}-K_{before}=3,\qquad\Delta G=1.$$

Три victims — число процессов в счётчике, а не три JVM, рестарта или ошибочных HTTP requests. Роли всех трёх victims отдельно не установлены; main target подтверждена по old containerID.

## Почему max0 допустим

`memory.events.local` содержит локальные события. `max` относится к достижению границы данной группы; `oom_kill` считает принадлежащие ей процессы, убитые любым OOM killer. Лимиты иерархические; victims дочерней группы не требуют роста её local max/oom при срабатывании ancestor boundary. `memory.oom.group` задаёт групповое убийство с исключением защищённых задач. [Linux cgroup v2](https://docs.kernel.org/admin-guide/cgroup-v2.html).

После воздействия parent Pod cgroup показала memory.max1342177280, local max32 и oom1, при local oom_kill0. Это согласуется с родительским лимитом и victims в дочерней cgroup. Parent before counters оригинальный helper не сохранил: измеренную дельту32или1 заявлять нельзя. В исправленный helper добавлены предварительные чтения parent limit/events.

> [!code]
> Первый physical helper реально вызвал OOM, затем ошибся на assert роста local max. Исходный FAIL сохранён. Actual old CRI exit снят отдельно; `verify_kernel_exit` проверена на реальных before/after/status. Она допускает local_max_delta0, требует positive victims/group deltas, main terminated137 и OOMKilled. Неправильные reason/exit/state отклонены тестами. Это исправление verifier, а не замена исходного отчёта задним числом.

## Как controller защитил обучение

Trial9 предложил Xms192/Xmx256MiB,CPU250/1300m,memory384/1280MiB. Все800warmup и1200measured HTTP requests получили success. Тем не менее controller записал `ServiceRouteError: Service/EndpointSlice changed across the traffic window` и не создал measurement9. Это первый сработавший guard; запись нельзя переименовывать в вымышленный «OOM error» модели.

Service имеет два backend; распределение HTTP между ними не измерено. Успешные ответы могли обслуживаться другим Pod. Критерий measurement требует согласованного cohort/route, поэтому успех HTTP не делает окно валидным. Физический OOM подтверждён независимо.

```mermaid
sequenceDiagram
    participant H as Operator helper
    participant K as Kernel
    participant C as Controller
    participant A as Kubernetes API
    H->>K: Bounded child allocation
    K-->>H: local victims3, group1
    K->>A: main OOMKilled137
    C->>A: Verify route after load
    A-->>C: EndpointSlice changed
    C->>C: Failure9, no observation
    C->>A: Rollback to safe_before
```

Итоговый Job завершился0:9attempts,5observations,4historicalfailures,pendingnull. Safe restored192/448MiB,400/1200m,448/896MiB; оба новых Pod/JVM/kernel limits проверены отдельно, restart0. Это safe из trial8, а не старый safe trial3. Faulted Pod отсутствует; временный class удалён вместе с ним. Немедленный helper cleanup после OOM не смог подтвердить удаление; это отдельно установлено после rollback.

Все16exported files/5736989bytes, старые journal prefixes и raw requests сохранены. GP observations после fault не увеличились. Две предыдущие попытки helper остановились до воздействия на alias guard и late-warmup guard. Поэтому trial8 завершён валидным observation; его не переписали в failure ради сценария. В нём происходил краткий operator exec/staging overhead, поэтому он не является benchmark без вмешательств.

> [!exam]
> **После рестарта counter0. OOM не было?** Новый процесс/cgroup имеет новую идентичность. Нельзя сравнивать его counter со старым как единую монотонную последовательность. Нужны сохранённые before/after/CRI и guard смены identity.

> [!exam]
> **Что доказано?** При конкретном настоящем групповом OOM candidate не принят, ложное GP observation не создано, предыдущий safe восстановлен. Не доказаны все варианты node OOM, потеря control plane или превосходство алгоритма.

Evidence: phase-6-online-kube-oom-injected.json(original FAIL), phase-6-online-kube-oom-main-exit.json, phase-6-online-kube-oom-physical-proof.json, phase-6-online-kube-oom-recovery-proof.json, phase-6-online-kube-oom-recovered/. Исправленный predicate проверен на actual captured evidence; повторное воздействие для сокрытия FAIL не выполнялось.
