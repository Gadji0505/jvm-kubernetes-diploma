---
tags: [experiments, pilot, jvm, cpu, code]
aliases: [Как усилить CPU нагрузку без изменения JVM конфигурации]
status: cpu-parameters-and-pilot-completed
created: 2026-10-29
---

# CPU профиль и новая лестница

Связи: [[56_Результаты_пилота_и_независимые_метрики]], [[55_Независимый_baseline_и_пилот_давления]], [[54_Потоковый_экспорт_без_ограничения_логов]], [[52_Обслуживание_и_завершённый_rollout_intent]].

## Зачем отдельный профиль

MIXED10000iterations/1MiB allocation при800RPS потреблял около0.4CPU cores из суммарного limit2. Это основание усилить вычислительную работу в следующем exploratory pilot, а не объявить поиск оптимальной конфигурации завершённым. Новые workload parameters требуют отдельной immutable configuration/session: их нельзя незаметно заменить внутри истории предыдущего пилота.

Выбран CPU profile с1000000iterations, allocationKib0, retainKib0. Ресурсы/JVM остаются128/512heap500/1000m512/1024MiB на Pod. Это не новый incumbent и не измеренная экономия: меняется работа одного запроса, а не настройки платформы.

> [!code]
> `WorkloadService.java`: для CPU allocationBytes=0; для ALLOCATION cpuIterations=0; CPU/MIXED/RETENTION выполняют зависимый xorshift/add loop. Checksum возвращается в WorkResult, поэтому вычисление имеет наблюдаемый результат. `WorkRequest.validate` ограничивает iterations по WorkloadLimits; source application.properties задаёт maxCpuIterations2000000. В actual Deployment не обнаружено command/args/envFrom/WORKLOAD/SPRING overrides; JAR hash подтверждён preflight.

Часть CPU loop в каждом шаге:

$$x\gets x\oplus(x\ll13),\quad x\gets x\oplus(x\mathbin{\mathrm{>>>}}7),\quad x\gets x\oplus(x\ll17),$$
$$x\gets x+\mathtt{0x9E3779B97F4A7C15}\pmod {2^{64}}.$$

В Java long операция `>>>` — unsigned right shift, а переполнение сложения сохраняет младшие64bits. Зависимость следующего значения от предыдущего ограничивает независимый параллелизм внутри одного запроса. Это не модель всех production Java workloads.100-кратное число iterations не доказывает100-кратный измеренный CPU cost: важны JIT, ветки и HTTP overhead.

## Что проверено перед большой лестницей

Actual owned preflight подтвердил3Ready nodes, terminal optimizer Jobs/Pods, VPAOff, одинаковый baseline, fresh JVM/JAR/kernel и restartCount0. Не было нового operator rollout: сохранён warmed cohort прошлого MIXED. Это не холодный запуск JVM.

На каждый Pod отправлен один отдельный API-proxy parameter acceptance request. Оба ответили profileCPU/allocatedBytes0/cpuIterations1000000/retainedBytes0, checksum1150925608514815854 при seed31. Запросы записаны в phase-7-cpu-pilot-parameter-probes.json. Они проверяют принятие параметров; API-proxy latency не используется как Service performance. Перед measured окнами предусмотрен обычный40s warmup.

> [!theory]
> allocatedBytes0 означает отсутствие специально заданного allocation workload, а не отсутствие любых аллокаций JVM. HTTP parsing, JSON responses, метрики и служебная работа всё ещё могут выделять память. Нулевую GC delta можно заявлять только после проверки сохранённых GC counters.

## Frozen plan

`docs/pilot-cpu-plan.md` и `infra/optimizer/pilot-cpu.json` запечатаны в ZIP **до** создания Job. Seal содержит hashes raw plan/config и canonical policy, rates/scales/profile/iterations. Canonical config SHA9ede4a8298d8fd28eabc4b98b3a115eaa916bd11e7b986a782ecde79f41698b7.

| Trial | RPS | Planned warmup | Planned measured |
|---|---:|---:|---:|
|1|25|1000|1500|
|2|50|2000|3000|
|3|100|4000|6000|
|4|200|8000|12000|
|5|400|16000|24000|

Static B5/seed31,40warm60measure/cooldown5, deterministic arrivals/concurrency32/timeout5. Итого planned31000warmup+46500measured; successes пока не заявлены. SLO200ms/error1%/coverage/completion/freshness и exact kernel guards не ослаблялись. Если baseline calibration отвергнута, нужно сохранить failure и фактический attempt count, а не запускать оставшиеся rates автоматически.

```mermaid
flowchart TD
    A[MIXED дал слабое среднее CPU давление] --> B[Отдельный CPU1M profile]
    B --> C[Actual preflight и две parameter probes]
    C --> D[Seal plan/config до Job]
    D --> E[Static25 → 50 → 100 → 200 → 400 RPS]
    E --> F[Terminal export, raw и Prometheus audit]
    F --> G[Следующие пилоты и повторные blocks]
```

## Текущее доказательство и ограничения

Offline CLI check и server dry-run прошли. Job jvm-optimizer-cpu-pilot-7-1 UID5af81bdd-42fd-48f6-a0d7-cbc80a24d641 создан однократно, Podnqkf2 подтверждён Running/restart0. Pinned engine source819e/image07b03 не менялся. Текущие203unit checks относятся к уже проверенной программе; новая configuration дополнительно проверена CLI и реальными probes. Во время измерений новые builds/tests не запускаются; doc editing/read-only UID observation остаются известной фоновой активностью.

Пока нет terminal raw audit, отсутствуют выводы о CPU saturation/latency/GC при этих rates. Даже успешная восходящая лестница — одна кампания с rate/time confounding, не независимые repeats и не сравнение алгоритмов. Старый MIXED figure builder имеет фиксированные подписи/шкалы своей серии: его нельзя слепо применить к CPU-данным с другим диапазоном задержек. Отдельный будущий auditor должен сверить workload/query parameters, actual contexts, same resources и возможные failures, не ослабляя проверку успешного прошлого sweep.

Предполагаемый размер порядка25MiB проверяется actual bytes/arrival после экспорта. Большие B97/repeats всё ещё требуют storage/архивирования/retention; один PVC request1GiB и текущий host free не заменяют бюджет хранения всего исследования.

> [!exam]
> **Почему CPU profile не означает GC=0?** Только явная payload allocation отключена; инфраструктура HTTP/JVM продолжает работать с объектами. **Почему не сравнить latency CPU и MIXED напрямую?** Это разные workloads/rates/seeds и warmed history; текущая задача — калибровка давления, а не causal head-to-head comparison.


Завершение: исходные данные и метрики проверены, результаты см. [[58_CPU_результаты_и_нулевые_GC_события]].


Завершение: CPU1M raw workload и метрики проверены; результаты и zero-GC интерпретация см. [[58_CPU_результаты_и_нулевые_GC_события]].
