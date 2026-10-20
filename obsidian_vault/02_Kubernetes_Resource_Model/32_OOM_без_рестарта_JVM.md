---
tags: [kubernetes, cgroups, oom, code, testing]
aliases: [OOM без рестарта, Kernel OOM counters]
status: java-docker-fault-tested
created: 2026-10-21
---

# OOM без рестарта JVM

Связи: [[02_Ресурсы_Kubernetes]], [[18_Runtime_Kubernetes_и_свежесть]], [[15_Окно_телеметрии_и_полнота]], [[27_Замкнутый_контроллер_и_границы_пробы]], [[31_Linux_runner_и_идентичность_образа]].

> [!theory] Ошибка вывода по одному главному процессу
> Контейнер является группой процессов. Kernel OOM killer может выбрать дочерний процесс, оставив основную JVM живой. Тогда containerID, JVM UUID и restartCount сохраняются. Поэтому из $\Delta R=0$ не следует $\Delta K=0$, где $K$ — число убитых OOM killer процессов в cgroup.

Это проверено физически: отдельный Java child выделял и трогал direct buffers в собственном Docker-контейнере с memory.max512MiB и запрещённым swap. У child был oom_score_adj1000, memory.oom.group0. Ядро завершило его с137; target JVM продолжила обслуживать HTTP с тем же UUID и restart0. kernel memory.events.local, `/configuration.memoryEvents.oomKills` и Prometheus показали переход0→1. Evidence: `docs/evidence/phase-6-child-oom-aedccfb06f14.json`; тестовый контейнер удалён после проверки владельца.

## Какие события различаются

| Поле memory.events.local | Смысл |
|---|---|
| max | попытки превысить memory.max, включая успешный reclaim |
| oom | достижение OOM-состояния при рассматриваемом отказе аллокации |
| oom_kill | процессы данной cgroup, убитые любым OOM killer |

Эти счётчики не обязаны быть равны. В проверке max вырос до41, oom и oom_kill — до1. Это один конкретный результат, не универсальное отношение. Java OutOfMemoryError также не равен kernel kill: он может возникнуть из-за Xmx/MaxDirectMemorySize при ещё доступной памяти контейнера. Основание — [Linux cgroup v2 documentation](https://docs.kernel.org/admin-guide/cgroup-v2.html).

`memory.events` включает поддерево; `memory.events.local` ограничен текущей cgroup. Наш sensor явно объявляет `scope=cgroup_v2_local`. Это подходит целевому непривилегированному Java-контейнеру без создаваемых вложенных cgroups. Нельзя молча переносить такой контракт на систему с делегированными дочерними cgroups.

## Как находится файл процесса

```mermaid
flowchart TD
  A[/proc/self/cgroup] --> B[Единственная unified membership 0::path]
  C[/proc/self/mountinfo] --> D[cgroup2 mount root и mountpoint]
  B --> E[Пересчитать путь относительно root]
  D --> E
  E --> F[memory.events.local]
  F --> G{Файл однозначный и ключи валидны?}
  G -->|да| H[Fresh exact long counters]
  G -->|нет| I[available=false и null counters]
```

Cgroup namespace может показывать membership `/`, а bind mount — корень поддерева. Простая конкатенация host path ошибочна. Парсер учитывает mount root, экранирование пробела/табуляции/newline/backslash в mountinfo, допустимость относительного пути и неоднозначные mounts. Unified membership разбирается как POSIX namespace path даже в Windows unit tests; filesystem mount path использует реальную платформу.

> [!code] Код и границы
> `CgroupMemoryEvents.snapshot()` читает metadata и kernel file заново на каждый вызов; размер чтения ограничен. Отсутствующие обязательные oom/oom_kill/max, повторный ключ, отрицательное значение, long overflow, чужой mount root или cgroupv1 означают unavailable. `WorkloadController.configuration()` возвращает snapshot; MeterBinder публикует availability gauge и реальные cumulative function counters. При отсутствии sensor значение counter — NaN, а не0.

Counters используют Long для точных HTTP-значений; Prometheus хранит float64 и потому имеет предел точности целых. В действующем physical trial значения малы. `observedAtEpochMillis` сохраняет время чтения target; runtime должен дополнительно сохранять локальные границы HTTP чтения и cohort identity.

## Как это должно участвовать в controller

Для неизменных Pod/container/JVM и cgroup path:
$$\Delta K=\sum_{p\in P}\left(K_p^{after}-K_p^{before}\right).$$
Убывание, отсутствующий counter или изменённая identity не дают валидного числового наблюдения. Рост означает safety violation даже при хорошей latency и restart0. Начальные counters необходимо сохранить до warmup, а перед learning сверить их ещё раз, включая восстановление после crash. Иначе OOM между измерением и durable accept может остаться незамеченным.

На checkpoint этой заметки реализован и физически проверен Java sensor. Python `window_to` ещё использует старый неполный вывод OOM0 по стабильному процессу; подключение counters к snapshots/TrialLedger/final safety veto — следующий обязательный шаг. До него нельзя объявлять OOM-защиту online контура завершённой. Исторические OOM0 в старых runtime reports означают лишь отсутствие основного container termination; исходные evidence не переписываются.

> [!exam] Почему не взять container_oom_events_total и округлить increase?
> cAdvisor документирует события OOM, а не строго число убитых процессов. Наличие series со значением0 ещё не доказывает работающий sensor; его надо проверить реальным событием. Prometheus increase дополнительно экстраполирует значения и может быть дробным. Для точного kill count здесь используется kernel integer delta в одном cgroup, с проверкой identity и отсутствия reset.

> [!exam] Что именно доказано тестом?
> Один настоящий child OOM в локальном Docker, совпадение kernel/Java/Prometheus и отсутствие restart основной JVM. Это не доказательство Kubernetes recovery или качества оптимизации. JUnit25/HTTP/OTLP прошли;6новых тестов проверяют parser/metadata/missing/ambiguity и реальные filesystem updates. Изменённый image ещё не развёрнут в kind на момент checkpoint.
