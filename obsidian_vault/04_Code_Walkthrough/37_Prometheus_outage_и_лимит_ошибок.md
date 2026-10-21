---
tags: [prometheus, safety, recovery, experiment]
aliases: [Недоступная телеметрия и остановка обучения]
status: verified
created: 2026-10-21
---

# Prometheus outage и лимит ошибок

Связи: [[36_Авария_оптимизатора_и_штатная_остановка]], [[35_Resume_и_реальное_Bayesian_предложение]], [[33_Счётчики_OOM_и_durable_safety]], [[30_CLI_конфигурация_и_возобновление]].

## Почему успешных HTTP недостаточно

> [!theory]
> HTTP latency показывает наблюдаемую задержку, но не доказывает отсутствие CPU throttling, GC pressure или kernel OOM. Допустимость измерения требует одновременно полного окна нагрузки и качественной телеметрии. Если второй части нет, значение objective неизвестно. Подстановка нуля, прогноза GP или штрафа как якобы измеренной величины исказила бы posterior.

Пусть $H_t$ — полное окно HTTP, $T_t$ — свежая согласованная телеметрия, $I_t$ — неизменная доказанная идентичность процесса/маршрута. Тогда условие обучения:

$$V_t=H_t\land T_t\land I_t.$$

При $V_t=0$ сохраняется failure record, но не пара $(x_t,y_t)$ для GP. Следует различать невалидное измерение и валидную, но худшую конфигурацию: trial2 сохранил objective и был откатан, trial6 objective не получил.

## Реальное воздействие и границы

В шестой пробе применён rollout: Xms256/Xmx576MiB, CPU500/1100m, memory448/1024MiB. Скрипт `scripts/fault_prometheus_service.py` сохранил Service и проверил Helm ownership, UID и resourceVersion. Затем CAS JSON Patch добавил selector с уникальным значением и собственную annotation. EndpointSlice перестал содержать готовые backend; запрос из фактического driver Pod к Prometheus Service стал недоступен.

Это разрыв транспорта через Service. Сам Prometheus продолжал работать; его Pod UID, главный containerID и restart count не изменились. Нельзя выдавать опыт за отказ процесса Prometheus или остановку scraping.

Доказанная недоступность до восстановления составила128.301s. Warmup800/800 и measure1200/1200 HTTP requests завершились успешно, однако controller записал `trial_error:PrometheusError`, выполнил rollback к192/512MiB,450/1000m,512/1024MiB и не передал шестое наблюдение в GP. Независимый API/JVM/kernel verifier подтвердил safe state. История:6attempts,3observations,3failed trials, pending отсутствует.

```mermaid
sequenceDiagram
    participant F as Fault helper
    participant K as Kubernetes API
    participant C as Controller
    participant P as Prometheus Service
    C->>K: Apply candidate and persist measuring
    F->>K: UID/RV guarded selector patch
    C->>P: Query with bounded retry
    P--xC: Transport unavailable
    C->>K: Roll back to safe configuration
    C->>C: Persist failure, no measurement
    F->>K: Conditional exact selector restore
```

## Как восстановление защищает чужие изменения

> [!code]
> `save()` сначала сериализует JSON во временный файл, flush/fsync, затем `os.replace`. Ошибка сериализации оставляет старую резервную копию целой. `restore()` проверяет Service UID, собственный nonce и текущий selector перед CAS patch. Если уже восстановлен исходный selector, повторный вызов только читает API. Чужая модификация не должна быть затёрта автоматическим finally.

Фактическое fault execution использовало fsync backup; последующее усиление до atomic replace проверено отдельно, а не приписано уже завершённому воздействию. Реальные проверки подтвердили: неправильный UID отклонён до patch; повторное восстановление не изменяет resourceVersion; ошибка сериализации не портит backup; временные файлы удаляются. Это не гарантия сохранности при потере host disk или отказе всей VM.

## Почему перезапуск не снимает stop

Серия неудач4–6 достигла limit3. Новый Job resume с TOTAL7 без reset завершился `TrialFailureLimit: Persisted consecutive failure budget exhausted`. Byte comparison показал: model/trial/config/request files не изменились; operations дополнился lifecycle. Нового proposal и HTTP trial7 нет. Иначе supervisor мог бы бесконечно перезапускать controller и обходить safety budget.

$$c_t=\begin{cases}0,&\text{валидное завершение},\\c_{t-1}+1,&\text{неудачная проба}.\end{cases}$$

Явный `--reset-failure-budget` должен оставить старые failures и observations, записать durable reset marker и потребовать свежий baseline. Сам отказ blocked resume не является новой trial failure: физическая проба не запускалась. Отдельная проверка reset ещё требуется.

> [!exam]
> **Почему не использовать успешный HTTP percentile шестой пробы?** Отсутствует обязательная ресурсная телеметрия. Наблюдаемая задержка сама по себе не подтверждает safety и не даёт полного вектора objective. Raw requests сохраняются как свидетельство выполненной нагрузки; GP получает только валидные наблюдения.

> [!exam]
> **Доказывает ли опыт любую устойчивость к Prometheus?** Он доказывает ограниченные retries, rollback, отсутствие выдуманной оценки и persistent stop при конкретном Service transport outage. Отказ Prometheus storage, неверные свежие значения и все варианты сетевого partition этим опытом не покрыты.

## Где проверять

`docs/evidence/phase-6-online-prom-outage.json`, `phase-6-online-prom-original-backup.json`, `phase-6-online-prom-checkpoint-guards.json`, `phase-6-online-prom-proof.json`, `phase-6-online-prom-failed/`, `phase-6-online-budget-blocked/`. Оба экспорта проверены replay трёх журналов; все старые prefixes сохранены. Эти функциональные проверки не являются сравнением алгоритмов.
