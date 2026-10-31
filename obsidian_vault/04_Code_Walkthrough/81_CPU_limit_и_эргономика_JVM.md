---
tags: [cpu, jvm, ergonomics, experiments, protocol]
aliases: [Почему изменение CPU limit не всегда чистый CFS опыт]
status: prepared-executor-and-seal-pending
created: 2026-10-31
---

# CPU limit и эргономика JVM

Связи: [[79_Аудит_JIT_GC_и_границы_scrape]], [[77_Временные_окна_CPU_и_throttling]], [[80_Аналоги_и_проверяемый_вклад]].

## Проверенная исходная точка

Read-only inventory подтвердил Docker29.8.2, три Ready nodes, 55 terminal Jobs и VPA Off. У двух текущих target JVM availableProcessors=1 и cpu.max=100000/100000; параметры JAVA_TOOL_OPTIONS включают Xms128m/Xmx512m/G1/GC logging, без явного ActiveProcessorCount. Текущие JVM имеют restartCount1 после восстановления среды и не считаются fresh экспериментальной cohort.

Снимок: `docs/evidence/phase-7-cpu-ergonomics-current.json`; namespace quota: `phase-7-cpu-followup-quota.json`. Namespace допускает limits.cpu8/requests.cpu4, limits.memory8Gi/requests.memory4Gi и pods8. Это верхние границы namespace, а не доказательство свободного физического ресурса перед будущим run.

## Два разных уровня ограничения

Квота задаёт бюджет CPU time в периоде:

$$C_{quota}=\frac{quota_{\mu s}}{period_{\mu s}}.$$

Для100000/100000 это1CPU. CPU request500m влияет на размещение и распределение при конкуренции, а не резервирует исключительно половину физического ядра. Число availableProcessors — представление JVM о доступных CPU, а не текущее измеренное потребление.

> [!theory]
> По [Java21 java command](https://docs.oracle.com/en/java/javase/21/docs/specs/man/java.html) ActiveProcessorCount переопределяет число CPU для расчёта некоторых thread pools, включая GC и ForkJoinPool. Этот параметр сам по себе не меняет cgroup quota. Обратное вмешательство — изменение CPU limit — может сопровождаться другой JVM ergonomics, поэтому причинный эффект resource policy нельзя автоматически приписать только CFS.

В следующем плане ActiveProcessorCount намеренно не добавляется: исследуется system-level CPU-limit intervention со стандартным поведением JVM. Actual availableProcessors и flags должны сохраняться, а возможная смена эргономики явно включается в интерпретацию. Эффект2000m ещё не измерен.

## Ограниченный план до данных

`docs/cpu-followup-protocol.md` задаёт два фактора: warmup160/640s и CPU limit1000/2000m на каждый target контейнер. Пять блоков по четыре treatments дают20freshdeployment runs. В каждом блоке порядок перемешан seed79032; traffic seed3000+block одинаков для всех четырёх combinations.

CPU2M400RPS, allocation/retain0, concurrency32, timeout5s. Measurement120s/staticB1. Heap128/512MiB, память512/1024MiB, CPU request500m, G1 неизменны. Planned arrivals4160000, из них960000measure; это не счётчик successes. Только traffic windows занимают10400s, без initialization/export/cooldown. Автоматического добавления arms или удвоения warmup после результата нет.

> [!code]
> `analysis/prepare_cpu_followup.py`: `schedule` формирует четыре treatments каждого блока; `configuration` проверяет исходный baseline/SLO/runner и пропускает каждый новый policy через production parser. Только верхняя граница CPU-limit axis расширяется с1500 до2000m для новых static treatments. `prepare` сохраняет protocol/schedule/base policy,20configs/20manifests и SHA index в новый ZIP. Kubernetes objects программа не создаёт.

Шесть тестов проверяют баланс/seeds/counts, все20 production policies, изменённые и boolean fields, сохранение SLO, отсутствие изменения исходного policy, содержимое ZIP и backoff0. Отдельный server dry-run принял40objects; follow-up Jobs после него отсутствуют. Kubectl вернул JSON stream из40documents: первоначальный single-JSON parser не подошёл, поток сохранён и разобран без повторного create. Это техническая проверка схемы, не эксперимент.

## Почему ещё нельзя запускать bundle

`docs/evidence/phase-7-cpu-followup-prepared.zip` имеет статус **PREPARED_NOT_EXECUTION_READY**,44entries. Старый executor/WAL требует30sessions, а initialization proof фиксирует CPU limit1000m. Его нельзя заставить принять20treatments обходом guards или дополнением вымышленными slots.

Нужны корректный20-slot executor, параметризованное before/after initialization proof для1000/2000m, fresh cohort/lag/UID verification, source/runtime seal и storage gate. В каждом run counters/age нужно сохранить до slot_audited, не откладывая извлечение до истечения Prometheus retention.

```mermaid
flowchart TD
    A[Документация и actual CPU inventory] --> B[Факторы warmup и CPU limit]
    B --> C[20 policies + manifests + SHA]
    C --> D[Unit и server dry-run]
    D --> E[Новый executor / init proof / storage gate]
    E --> F[Pre-data execution seal]
    F --> G[Fresh JVM и actual measurement]
```

> [!exam]
> **Вопрос:** зачем новая серия, если уже есть30опытов?
>
> **Ответ:** старая серия показала отказ заранее принятого критерия и не различала CPU-limit intervention и увеличение прогрева. Новый finite design задаёт эти факторы до данных, сохраняет все outcomes и не заменяет старые результаты. Он не является основным сравнением алгоритмов и не гарантирует выбора универсального warmup.

> [!exam]
> **Вопрос:** почему при повышении CPU limit нельзя сразу сказать, что найден эффект CFS?
>
> **Ответ:** могут измениться и планировочные ограничения, и представление JVM о доступных CPU. Здесь это комплексное resource-policy intervention; отдельный механизм без дополнительных контролей не идентифицируется. Факт изменения задержки ещё предстоит измерить.
