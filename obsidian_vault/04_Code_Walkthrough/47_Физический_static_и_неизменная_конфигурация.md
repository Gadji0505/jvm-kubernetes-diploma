---
tags: [experiments, static, kubernetes, reproducibility, code]
aliases: [Зачем измерять одну конфигурацию шесть раз]
status: live-verified
created: 2026-10-21
---

# Физический static и неизменная конфигурация

Связи: [[44_Durable_direct_поиск_и_физический_бюджет]], [[45_Конфигурация_direct_и_общий_CLI]], [[46_Новый_direct_runner_и_проверка_образа]], [[34_Первый_online_baseline_в_Kubernetes]], [[38_G1_ZGC_JIT_и_честный_прогрев]], [[28_Service_и_причинность_измерения]].

## Задача реального запуска

После offline/HTTP проверок нужно доказать, что direct selector действительно исполняется с Kubernetes API, Service traffic, Prometheus и PVC. Для static ожидается одна и та же конфигурация в каждом proposal, но новая нагрузка и новый Measurement для каждого trial ID. Копирование предыдущего результата дало бы красивую, но ложную историю.

Объявлен functional budget B6: baseline и5static попыток. Population2 сохраняется в typed options, но static не использует population search. Остальные direct методы будут проверяться отдельно; B6/pop2 позволит выполнить не только initial population, но и её обновление. Эта кампания не является сравнительным экспериментом: исходное состояние следующих методов может отличаться после предыдущих принятий.

> [!theory]
> Конфигурация — управляемый параметр, измерение — случайный результат в конкретном временном окне. Даже при $x_t=x_0$ обычно $y_t\ne y_{t-1}$ из-за scheduling, GC/JIT, cache и фоновых процессов. Static baseline нужен для оценки поведения без поиска и временной вариативности, а не для получения постоянного objective по определению.

$$x_1=\dots=x_6=x_{baseline},\qquad y_t=J(x_{baseline},z_t)+\varepsilon_t.$$

Шесть окон одного работающего приложения не становятся шестью независимыми seeds или холодными запусками. Серийная зависимость и отсутствие новой JVM между static trials ограничивают статистическую интерпретацию. Функциональный warmup40s также не доказывает стационарность каждого JVM/GC режима.

## Привязка baseline к фактической JVM

`prepare_direct_functional.py` не применяет Helm defaults. Он читает точные own nodes, terminal optimizer Jobs/Pods, VPA policies, Deployment→ReplicaSet→Pod owner UID chain, desired/status resources и `/configuration`. Два Pod должны быть ready/restart0, иметь ожидаемый CRI image, одинаковые фактические ресурсы и heap. Отдельные operator reads проверяют JAR SHA, memory.max, cpu.max и точные kernel memory events. Повторная выборка Pod identities ограничивает интервал наблюдения.

Фактическая baseline первого static запуска:

| Параметр | Значение |
|---|---:|
|Xms / Xmx|192 /448МиБ|
|CPU request /limit|400 /1200m|
|Memory request /limit|448 /896МиБ|
|Replicas|2|
|Kernel oom_kill /restarts при preflight|0 /0 на обоих Pod|

Предыдущая BO кампания завершилась с этой конфигурацией. Новая сессия использует новый source/image, собственные configuration/model/trials/operations files; прежний BO journal не продолжается. Свежий preflight подтверждает actual state, а не доверяет только старой таблице.

> [!code]
> Подготовка берёт общие SLO/traffic/window/change limits из `infra/optimizer/functional.json`, заменяет baseline реальной конфигурацией и создаёт schema2 с выбранным method/B6/pop2/seed17. `parse_configuration` заново валидирует весь документ. Оба output files создаются exclusive, существующая история не перезаписывается. Проверка повторной команды действительно получила отказ до API; config/report hashes остались прежними.

Preflight остаётся operator read-only proof. Он не заменяет authenticated controller binding, Service route proof и свежие Prometheus series внутри измерения. Настоящий Job обязан отдельно пройти эти проверки.

## Реальное окно и журнал

Профиль каждой попытки сохраняет40s warmup и60s measurement при20RPS MIXED, allocation1024KiB иCPU10000iterations. Ожидаются800warmup и1200measured arrivals; фактические counts/success/drops должны быть проверены по raw logs, а не подставлены как константы результата. Telemetry использует step5s/rate window30s и source freshness bounds. Cooldown остаётся5s.

```mermaid
flowchart TD
    P[Read actual target and kernel] --> C[New immutable static config]
    C --> J[Pinned direct Job and own session]
    J --> B[Physical baseline]
    B --> S[Five fresh static windows]
    S --> T[Terminal Job]
    T --> E[Readonly shared-lock export]
    E --> A[Independent raw and journal audit]
    A --> K[Actual final API JVM kernel proof]
```

Конкретный Job: `jvm-optimizer-direct-static-7-0e`, UID `f04385bc-be3c-4503-9835-730ba9c634c0`, session `direct-static-7-0e`. Он запущен через server dry-run/create с pinned manifest07b03... и source819e... . Запуск не дублируется при timeout наблюдения. Operator WAL progress — только best-effort чтение завершённых строк, а не атомарный export. Конечная проверка разрешена после terminal state и захвата readonly shared locks.

Job завершился Complete/exit0/restart0 за645s:6attempts/6observations/0failures/pendingnull. Экспортированы13source files/4647116bytes; readonly shared-lock helper удалён, PVC сохранён. Generic replay/raw audit и отдельный static proof прошли. Все шесть окон/raw logs различны, конфигурация и обе JVM identities совпали с preflight. Каждый warmup дал800/800success, measurement1200/1200success; суммарно4800+7200success, failed/dropped0. В каждом окне13/13fresh steps, coverage1, kernelOOMdelta0/restarts0. Final API/JVM/kernel proof подтвердил те же ресурсы.

| Trial | Mode | p95, ms | p99, ms | J | Keep candidate |
|---|---|---:|---:|---:|---|
|1|baseline|2.802639|3.892840|0.337802639|True|
|2|static|2.772007|3.593285|0.337772007|True|
|3|static|2.668029|3.326889|0.337668029|True|
|4|static|2.690184|3.677712|0.337690184|False|
|5|static|2.649367|3.744402|0.337649367|True|
|6|static|2.550970|3.430982|0.337550970|True|

Resource contribution неизменна: $0.4(400/1000)+0.4(448/1024)=0.335$. Поэтому $J=0.335+0.001L_{95}$. В trial4 latency/objective немного хуже incumbent3, вследствие чего keep=False. Конфигурация candidate и safe_before одинаковы: это не откат с реально изменённых ресурсов. Валидное наблюдение4 остаётся в модели; failure не создаётся. Разброс p95 2.550970–2.802639ms нельзя приписывать поиску или экономии ресурсов.

Источники: `docs/evidence/phase-7-direct-static/verification.json`, `static-proof.json`, `static-windows.csv`, `actual-target.json` и original13raw files с export hashes. `verify_static_session.py` дополнительно сопоставляет preflight/final/window JVM identities, full raw headers/counts/success и distinct windows; он не заменяет generic independent quantile/kernel/route audit. Во время наблюдения первая PowerShell Tee-Object команда имела ошибку параметров; остановлен только attested host observer PID20444, Job не перезапускался. Исправленный наблюдатель75729 завершился0. Дополнительные typed memory-source/exact-MiB guards helper проверены на первоначальном сохранённом actual preflight; они не выдаются за отдельный повтор физического запуска.

После завершения и фиксации static запущена отдельная random-сессия direct-random-7-0e с новым fresh preflight той же фактической baseline и B6/pop2/full40/60 windows. Job UID006eeacb-1698-4ff8-9124-7205fe3c235c подтверждён Running/ready1; результаты пока не заявлены. Это следующий функциональный тест, не готовое сравнение со static.

> [!exam]
> **Зачем static проходит actuator, если ресурсы не изменились?** Для одинакового physical protocol: controller проверяет actual state, intent, readiness, kernel counters, Service и измеряет новую нагрузку. Неизменность конфигурации не разрешает пропустить эти проверки или переиспользовать score.

> [!exam]
> **Если static p95 станет лучше, оптимизатор что-то улучшил?** Нет. Конфигурация не менялась; различие связано с временными условиями и шумом. Оно полезно для понимания вариативности, но не является эффектом поиска.
