---
tags: [safety, recovery, baseline, journal, experiment]
aliases: [Как продолжить обучение после failure budget]
status: cluster-verified
created: 2026-10-21
---

# Явный reset и новый baseline

Связи: [[37_Prometheus_outage_и_лимит_ошибок]], [[30_CLI_конфигурация_и_возобновление]], [[35_Resume_и_реальное_Bayesian_предложение]], [[38_G1_ZGC_JIT_и_честный_прогрев]].

> [!theory]
> История ошибок и текущая серия ошибок — разные сущности. Разрешение продолжить физические испытания не превращает старые failures в успешные observations и не делает старый baseline актуальной калибровкой после вмешательства оператора. Поэтому reset является отдельным durable событием; прежние записи сохраняются.

## Реальная последовательность

Trials4–6 завершились failures: авария процесса, штатная отмена незавершённой пробы и недоступность Prometheus. Limit3 остановил кампанию. Новый Job без reset отказался до предложения и нагрузки. После восстановления доступности approval service отдельный Job `jvm-optimizer-online-6-5e-reset` запущен с `resume --trials 7 --reset-failure-budget`; runtime image, config и PVC остались теми же. До запуска проверены3Ready nodes, Bound PVC, отсутствие живых writer и исходный Prometheus selector.

Контроллер сохранил событие `controller_failure_budget_reset` с after_trial6, holder и временем; выбрал фактическую safe configuration192/512MiB,450/1000m,512/1024MiB для нового baseline7. Это не возврат к исходным Helm values128/512,500/1000m. Reset не очищает PVC и не переписывает model journal.

```mermaid
stateDiagram-v2
    [*] --> Stopped: failures4..6 достигают limit3
    Stopped --> Stopped: resume без reset, нет новой пробы
    Stopped --> ResetRecorded: explicit flag и запись after_trial6
    ResetRecorded --> Baseline7: новая реальная калибровка actual safe
    Baseline7 --> Ready: valid observation, серия failures0
    Baseline7 --> Stopped: baseline rejected
```

## Что именно подтвердили

Job завершился0 за110s. В trial7 отдельно выполнены800warmup и1200measured successful HTTP requests,13/13fresh telemetry steps, kernel OOM delta0 и restarts0. Измерены p95=2.989354ms, p99=4.433129ms, meanCPU≈0.06814cores, memory peak≈614.383MiB, heap peak≈149.069MiB. Полная запись measurement сохранена в `phase-6-online-budget-reset-proof.json`; это наблюдение конкретного окна, а не универсальные характеристики JVM.

Независимый аудит проверил replay трёх journal hash chains, raw counts/quantiles, kernel counters и route bracket. API/JVM/kernel readback подтвердил прежние safe resources на обоих Pod. CLI сообщает total_attempts7, observations4, failed_trials3, new_attempts1, pendingnull. В GP добавилось четвёртое реальное наблюдение; три прежних failures остаются failures.

Все14экспортированных файлов занимают4201186bytes. Старые model/trial/operations prefixes сохранены; все старые raw request files и configuration byte-identical. Readonly exporter удалён, PVC сохранён. Предварительная попытка экспорта при ещё Running Job была отклонена до создания helper/output; повторный export выполнен только после terminal state.

> [!code]
> `OnlineController.run` записывает reset в operations journal до новых предложений, сохраняет `_failure_reset_after`, а `_reference` требует новую калибровку после границы reset. Исторические observations модели не удаляются. Physical trial budgetTOTAL7 учитывает все6предыдущих попыток, поэтому этот запуск исполняет ровно одну новую пробу.

Для серии после reset удобно обозначить $r=6$ и считать только failures с $t>r$ до ближайшего успешного завершения. При этом общая история $D_{all}$ сохраняется:

$$D_{after}=D_{before}\cup\{(x_7,y_7)\},\qquad |D_{before}|=3,\quad |D_{after}|=4.$$

Сброс counters без durable marker был бы неустойчив к crash; очистка всей истории уничтожила бы знания и доказательства. У нас сохранены marker и byte prefixes. Это не гарантия от потери самого PVC или всей Docker VM.

> [!exam]
> **Старый и новый baseline одинаковы по параметрам. Почему результаты различаются?** Конфигурация совпадает, но окно начинается существенно позже; меняются фоновые условия, JIT/GC/cache и шум. Повторная калибровка проверяет текущую работоспособность. Одно уменьшение p95 не доказывает улучшения алгоритма и не должно выдаваться за paired comparative result.

> [!exam]
> **Можно ли автоматически reset после каждой ошибки?** Это обошло бы смысл stop budget. Reset — явное действие с записью в журнал. Обычный новый процесс без флага уже реально проверен и не смог начать новую пробу.

Evidence: `docs/evidence/phase-6-online-budget-reset/`, `phase-6-online-budget-reset-result.txt`, `phase-6-online-budget-reset-proof.json`. Поведение reset подтверждено actual cluster, а не только HTTP protocol fixtures. Сравнение методов оптимизации и Kubernetes OOM fault остаются отдельными задачами.
