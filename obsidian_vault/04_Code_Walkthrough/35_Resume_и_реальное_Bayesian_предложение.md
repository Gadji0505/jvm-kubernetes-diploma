---
tags: [code, bayesian, kubernetes, recovery, evidence]
aliases: [Реальный Bayesian trial, Resume без повторной baseline]
status: live-three-trials-verified
created: 2026-10-21
---

# Resume и реальное Bayesian предложение

Связи: [[34_Первый_online_baseline_в_Kubernetes]], [[30_CLI_конфигурация_и_возобновление]], [[33_Счётчики_OOM_и_durable_safety]], [[26_Журнал_решений_контроллера]], [[29_Ограниченный_шаг_и_фиксированные_оси]].

> [!theory] Продолжить обучение — не начать заново
> Новый процесс должен восстановить observations, RNG/GP policy и physical trial ledger, сверить actual cluster state и выполнить только оставшийся бюджет. Если он незаметно заменит историю новой пустой baseline, это будет другая сессия и другой эксперимент.

## Физический результат

Job `jvm-optimizer-online-6-5b-resume` использовал тот же image/runtime/config/PVC/session, что первая baseline. Ему задан TOTAL3: уже было1trial, следовательно оставалось2. Новый процесс завершился0 за4m40s; total_attempts3, new_attempts2, observations3, failed_trials0, pendingnull. Полные model/trials/operations prefixes и исходный baseline request log сохранены byte-for-byte, а не восстановлены по пересказу.

$$N_{remaining}=\max(0,N_{total}-N_{recorded}).$$
Прерванные attempts также входят в recorded; бюджет не означает «столько же дополнительных успешных наблюдений».

| Trial | Mode | Xms/XmxMiB | CPU request/limitm | Memory request/limitMiB | p95ms | Objective | Решение |
|---|---|---|---|---|---:|---:|---|
|1|baseline|128/512|500/1000|512/1024|3.391|0.403391|оставить|
|2|initial|128/640|600/600|704/1280|4.241|0.519241|откатить|
|3|bayesian|192/512|450/1000|512/1024|3.835|0.383835|оставить|

Во всех3окнах measured1200/1200success, warmup800/800, coverage13/13 и kernel killdelta/restarts0. Trial2 был валидным и SLO-feasible, но его weighted objective хуже incumbent: rollback не означает technical failure. Его настоящее observation осталось в модели и использовалось при выборе третьего предложения.

## Что именно учитывает objective

$$J=0.4\frac{CPU_{request}}{1000}+0.4\frac{Memory_{request}}{1024}+0.2\frac{L_{95}}{200}.$$
Для trial3 CPU term уменьшился, memory term сохранился, latency term вырос. Именно этот tradeoff привёл к принятию. Нельзя говорить, что latency улучшилась:3.835ms больше3.391ms. Нельзя подменять выделенный request фактическим CPU usage. Один принятый trial не доказывает превосходства BO над другим алгоритмом.

GP перед trial3 обучался на двух действительных измерениях. В persisted Proposal есть predicted_mean0.4564343661 и predicted_std0.0577171824, mode=bayesian. После actual измерения objective получен0.3838353245. Это реальное обновление surrogate и физический callback, а не оптимизация synthetic функции. Двух точек недостаточно для вывода о калибровке posterior в полном пространстве.

```mermaid
flowchart LR
  A[Сохранённая baseline1] --> B[Новый resume process]
  B --> C[Actual safe state + Lease]
  C --> D[Trial2 initial / rollout / fresh load]
  D --> E[Valid observation + rollback]
  E --> F[GP fit on2real observations]
  F --> G[Trial3 Bayesian / rollout / fresh load]
  G --> H[Accept / model.tell / durable complete]
  H --> I[Новый recover-only process /0new traffic]
```

> [!code] Независимые проверки
> `scripts/verify_online_session.py` повторно проверяет hash-chain/semantic replay, raw request counts и quantiles, exact kernel deltas и route brackets; weighted objective пересчитывается по конфигурации/реальному p95. `scripts/verify_online_target_state.py` отдельно читает actual Pod desired/applied resources, JVM heap и kernel cpu.max/memory.max обоих Pod. Финальная конфигурация действительно работает: Xms192/Xmx512, CPU450/1000m, memory512/1024MiB.

## Recover без новых запросов

Ещё один Job `jvm-optimizer-online-6-5b-recover` выполнил recover и завершился0. Текущая безопасная конфигурация отличается от исходной baseline, но совпадает с последним accepted trial. Model/trial/config/raw-request bytes остались полностью прежними; operations только дополнился lifecycle events. Новых attempts/observations/нагрузки нет. Это recovery уже завершённой истории; hard-crash pending operation ещё требует отдельного теста.

## Как безопасно читать историю

Exporter теперь проверяет завершённость writer Pods и Jobs и открывает journal lockfiles read-only с POSIX shared nonblocking flock. Во время чтения writer не сможет взять exclusive journal lock. Экспорт завершённой baseline с этими locks дал тот же archive SHA и все те же source hashes. Попытка экспорта при активном resume реально отклонена до создания helper Pod/output directory. PVC сохраняется; удаляется только собственный exporter после проверки UID.

> [!exam] Почему observations3, хотя trial2 откатился?
> Его измерение достоверно. Objective оказался хуже incumbent, поэтому ресурсы возвращены, но GP всё равно получает настоящую цену и constraints. Изъять неудобную точку означало бы исказить обучение и эксперимент. Отсутствующие/невалидные данные учитываются отдельно как failed attempt без числового score.

> [!exam] Уже можно заявить экономию10%?
> Можно точно назвать установленный CPU request500→450m в одном accepted trial. Доказательство устойчивой экономии или преимущества алгоритма требует повторов, независимой validation load и одинакового бюджета конкурирующих методов. Здесь показана функциональная работа контура; latency немного увеличилась, а requests и usage — разные величины.

Evidence: `docs/evidence/phase-6-online-three-trials/`, `phase-6-online-resume-prefix-proof.json`, `phase-6-online-recover-no-traffic-proof.json`, `phase-6-online-active-export-rejection.json`. Следующие обязательные случаи — физический crash нового optimizer, Prometheus outage и kernel OOM/restart в Kubernetes.
