---
tags: [code, cgroups, safety, recovery, journal]
aliases: [Durable OOM safety, OOM window]
status: protocol-tested
created: 2026-10-21
---

# Счётчики OOM и durable safety

Связи: [[32_OOM_без_рестарта_JVM]], [[18_Runtime_Kubernetes_и_свежесть]], [[26_Журнал_решений_контроллера]], [[27_Замкнутый_контроллер_и_границы_пробы]], [[30_CLI_конфигурация_и_возобновление]].

> [!theory] Счётчик относится к источнику
> Число1 само по себе ничего не говорит об этой пробе. Нужны два readings одного cgroup, привязанные к тому же Pod/container/JVM. Новая cgroup с нулём не означает, что прежняя cgroup не пережила OOM. Reset и смена источника не складываются как отрицательная поправка.

Для каждой пары неизменных identities $p$:
$$\Delta K_p=K_p(t_b)-K_p(t_a)\ge0,\qquad \Delta K=\sum_{p\in P}\Delta K_p.$$
Сначала проверяются source path, все cumulative counters и source-clock monotonicity; только после этого вычисляется сумма. Так рост на одном Pod не может быть замаскирован reset другого.

## Разделение resource recovery и достоверного измерения

`MemoryEvents.from_target` возвращает None при unavailable/невалидной target JSON schema. Raw configuration сохраняется в PodRuntime для аудита. Статические сведения heap/resources/cohort остаются доступными: отсутствие датчика не должно лишать контроллер способности откатить опасную конфигурацию.

`RuntimeSnapshot.memory_events` уже требует полный достоверный набор. `window_to` сравнивает static runtime и identities, затем считает exact kernel delta. Поле PodRuntime.memory_events исключено из static equality, иначе обычный новый timestamp выглядел бы как изменение конфигурации и ломал акторы.

> [!code] memory_events.py
> Frozen MemoryEvents проверяет canonical Linux paths и local scope, целые неотрицательные Java-long counters, обязательное время чтения. Bool/float/string не преобразуются в int. `from_dict` проверяет точную схему журнала; `from_target` — отдельную camelCase HTTP schema с available=true и отсутствующей причиной ошибки. `delta` отвергает другой source и убывание счётчиков/clock.

## Где начинается отсчёт

```mermaid
sequenceDiagram
  participant C as Controller
  participant J as Durable journals
  participant K as Kubernetes/JVM
  C->>K: Pre-apply runtime и kernel counters
  C->>J: fsync pre-apply runtime
  C->>K: Apply/Ready
  C->>C: Same-process delta0 или new-container lifetime kills0/restarts0
  C->>J: applied cohort + initial counters, schema4
  C->>K: Fresh warmup/measure/drain
  C->>K: Post-window runtime
  C->>J: Raw before/after + assessment decision
  C->>K: Accept или rollback, свежая проверка перед learning
  alt Counter вырос или unavailable/reset/source changed
    C->>J: durable safety revoke
    C->>K: Rollback
  end
  C->>J: model tell/fail, terminal event
```

Если начинать счётчик только после readiness, можно пропустить OOM при resize или запуске новой JVM. Поэтому controller записывает pre-apply runtime и проверяет сохранившийся process через применение. Новый rollout container, у которого уже были kill/restart, не считается безопасным. Такой отказ до полной нагрузки не получает выдуманного числового результата.

Существующий baseline может иметь historical kill count1 после старого отклонённого кандидата. Это не вечный запрет: новый trial проверяет новую delta. Для нового container cumulative count1 означает событие уже в его короткой жизни; оно должно учитываться.

## Почему нужен новый ledger

Schema4 applied event хранит MemoryEvents в том же порядке, что cohort и restart counts. Количество элементов должно совпадать. После crash/reopen контроллер располагает исходным counter baseline и может отозвать уже decided accept, если до model resolution обнаружился новый kill. Schema3 автоматически не преобразуется: недостающие initial counters невозможно честно восстановить по текущему значению. Старые файлы не удаляются.

> [!code] Где связываются проверки
> `controller._measure` требует sensor до мутаций, записывает pre-apply runtime, проверяет startup/apply interval, затем делает ledger.applied(..., before.memory_events). `RuntimeSnapshot.window_to` передаёт delta в Measurement. `controller._finalize` сверяет fresh counters с persisted initial values и пишет revoke до learning. Resource rollback использует static snapshot и работает при MemoryEvents=None.

## Measurement и acceptance различаются

| Событие | Модель | Candidate |
|---|---|---|
| Kill внутри bracketed traffic window | действительное measurement с kill>0, constraint violation | rollback |
| Sensor пропал до завершения окна | model.fail, без fabricated score | rollback |
| Kill после закрытого окна до learning | исходное валидное measurement сохраняется без изменения | отдельный safety revoke и rollback |
| Invalid/reset/source change перед финализацией | исходное окно не переписывается задним числом | отдельный safety veto |

В третьей строке нельзя добавить событие будущего в уже закрытое окно. Но сохранить конфигурацию тоже нельзя. GP получает исходное наблюдение, журнал независимо показывает veto; следующее предложение использует фактически восстановленный safe state. Это не гарантия безопасности произвольной будущей нагрузки.

> [!exam] Если процесс упал после decision accept, достаточно перечитать текущий счётчик?
> Без durable initial значения нет: current1 мог быть как historical1, так и новым1. Schema4 сохраняет исходную точку и source. Протокольный тест действительно закрывает и открывает model/ledger files, увеличивает counter после decision, запускает recovery новым controller и подтверждает rollback без повторной нагрузки.

> [!exam] Гарантирует ли это отсутствие OOM всегда?
> Нет. Это проверка конкретных границ физической пробы до model resolution. OOM после последней проверки возможен; cooperative Lease также не является server fencing. Доказательства относятся к наблюдаемому интервалу и объявленной local cgroup scope. Непрерывный мониторинг и cluster fault E2E требуют отдельных проверок.

Targeted проверки:6parser tests включая сохранённый реальный child-fault JSON; файловый replay/schema4 и KubeHTTP;8controller cases для apply/startup/traffic/post-window/missing/reopen. Full regression:148unit3.554s+121HTTP218.112sPASS,strict0, phase-6-oom-controller-regression.txt. Новые image ещё не считаются проверенным online запуском на этой стадии.
