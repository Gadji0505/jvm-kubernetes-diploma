---
tags: [experiments, random, rollout, objective, code]
aliases: [Почему все случайные кандидаты откатились без ошибки]
status: live-verified
created: 2026-10-21
---

# Физический random и валидный rollback

Связи: [[47_Физический_static_и_неизменная_конфигурация]], [[44_Durable_direct_поиск_и_физический_бюджет]], [[45_Конфигурация_direct_и_общий_CLI]], [[26_Журнал_решений_контроллера]], [[48_Проверяемый_XLSX_и_расчёт_целевой_функции]].

## Реальная сессия

Job `jvm-optimizer-direct-random-7-0e`, UID006eeacb-1698-4ff8-9124-7205fe3c235c, завершился за820s:6attempts/6observations/0failures/pendingnull, optimizer exit0/restart0. Использован тот же pinned direct runner07b03.../source819e..., fixed B6/pop2/seed17,40s warmup/60s measurement/20RPS. Перед запуском свежий operator preflight подтвердил owned target, VPAOff/no active writer и фактическую baseline192/448MiB,400/1200m,448/896MiB.

Каждый из5random candidates реально измерен через rollout. Все5не улучшили incumbent objective и получили rollback; operations journal содержит5rollout_trial_begin и5rollout_rollback_confirmed. Это первые реальные direct trials с изменением конфигурации, а не одна static repetition и не predicted acquisition evaluations.

> [!theory]
> Технический failure означает отсутствие пригодного результата. Валидный кандидат с более высокой J предоставляет результат, но не принимается. Поэтому шесть observations и ноль failures совместимы с пятью rollback. Система должна сохранить такие данные: их удаление исказило бы оценку метода и число дорогих попыток.

## Все попытки, включая отклонённые

В grouped configuration указаны Xms/XmxMiB, CPUrequest/limit m, memoryrequest/limitMiB.

| Trial | Configuration | p95, ms | p99, ms | J | Keep |
|---|---|---:|---:|---:|---|
|1|192/448,400/1200,448/896|2.686440|3.509055|0.337686440|True|
|2|128/640,600/600,704/1280|3.610056|11.238099|0.518610056|False|
|3|256/384,450/600,704/1408|3.554995|4.731224|0.458554995|False|
|4|256/384,500/1400,832/1536|4.153659|5.449043|0.529153659|False|
|5|192/640,500/1500,448/1536|3.757104|5.280306|0.378757104|False|
|6|256/448,450/900,704/896|3.778615|9.627552|0.458778615|False|

Все шесть конфигураций различны. Каждый warmup содержит800/800success, measurement1200/1200success, dropped/failed0. Всего4800+7200success; в каждом окне13/13fresh steps/coverage1, exact kernelOOMdelta0/restarts0. Memory limits и CPU limits не являются слагаемыми текущей функции ресурсной стоимости; вклад задают requests, latency — отдельное слагаемое. Более высокий limit поэтому не компенсирует более дорогой request в J автоматически.

## Что доказывают аудиторы

Readonly shared-lock exporter сохранил13source files4991386bytes; tokenless helper удалён, PVC сохранён. `verify_online_session.py` проверил three hash chains/replay, immutable strategy/runtime binding, независимые raw counts/quantiles, exact memory events и Service bracket.

`verify_direct_physical_trace.py` дополнительно сверяет все6параметров каждого candidate с actual runtime_before/runtime_after: desired resources равны applied status, heap bytes соответствуют Xms/Xmx, timestamps/raw paths различны, complete steps полны, predictions отсутствуют. Он формирует `direct-windows.csv` и `direct-physical-proof.json`, после чего перепроверяет source hashes. Это проверка физического candidate, а не только текста proposal.

```mermaid
flowchart TD
    B[Actual safe baseline] --> R[Seeded random proposal]
    R --> A[Real rollout and ready]
    A --> M[Warmup and fresh measurement]
    M --> V[Valid SLO and objective]
    V --> W{J no worse than incumbent?}
    W -->|No| K[Confirmed rollback]
    K --> L[Keep actual observation]
    L --> N[Next attempt consumes budget]
```

> [!code]
> Candidate desired/status resources сверяются в каждом Pod; `initial_heap_bytes` и `maximum_heap_bytes` сравниваются с proposal MiB×1024². Final audit отдельно прочитал нынешние Pod/JVM и kernel cpu.max/memory.max после последнего rollback: actual safe соответствует исходной baseline. Идентичность JVM между разными trials не обязана сохраняться, поскольку heap changes требуют rollout; внутри измерительного окна cohort обязан совпадать.

Финальная конфигурация та же, что в baseline, но процессы после rollout/rollback новые. Источники: `docs/evidence/phase-7-direct-random/{verification.json,direct-physical-proof.json,direct-windows.csv,actual-target.json,export-manifest.json}` и original raw files.

## Почему это ещё не сравнение алгоритмов

Baseline уже получена предыдущим BO, а бюджетrandom только6попыток при слабом20RPS. Все отклонения здесь не доказывают превосходства BO, static или другой стратегии. Static использовал горячие неизменные JVM, random — новые процессы после rollout; одинаковые40s warmup не гарантируют одинаковую степень JIT/GC стационарности. Для сравнительного вывода нужны пререгистрация, контролируемый reset, достаточная нагрузка, repeats/seeds и независимая validation.

Во время random на host формировался XLSX ранее проверенных static-данных. Это дополнительная фоновая активность; trace не объявляется benchmark изолированной производительности. Проверяемое утверждение ограничено корректным физическим исполнением, измерениями, откатами и сохранением истории.

> [!exam]
> **Ноль принятых candidates означает, что random сломан?** Нет. Функциональность доказывают реальные предложения, применение, новые измерения, objective assessment, rollback и сохранённый бюджет. Качество поиска оценивается отдельным сравнительным экспериментом.

> [!exam]
> **Почему не остановиться после первого плохого candidate?** Это изменило бы объявленный бюджет и позволило бы выбирать удобные результаты. Выполняется полный B, кроме заранее заданного safety stop; все failures и valid negative outcomes сохраняются.
