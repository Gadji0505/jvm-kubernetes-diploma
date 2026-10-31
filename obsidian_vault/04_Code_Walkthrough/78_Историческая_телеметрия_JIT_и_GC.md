---
tags: [jit, gc, telemetry, reproducibility, experiments]
aliases: [Дополнительные исторические метрики прогрева]
status: captured-and-independently-audited
created: 2026-10-31
---

# Историческая телеметрия JIT и GC

Дополнение: численный аудит завершён отдельно — [[79_Аудит_JIT_GC_и_границы_scrape]]. Raw receipt сохраняет исходный статус CAPTURED_NOT_YET_AUDITED; независимый результат PASS записан в outputs/historical-telemetry-audit/audit.json, без переписывания первичного свидетельства.

Связи: [[77_Временные_окна_CPU_и_throttling]], [[76_Статистика_прогрева_и_отказ_выбора]].

## Что удалось сохранить

После восстановления Docker Desktop проверены три Ready nodes, отсутствие активных Jobs (55 сохранённых terminal Jobs), только две Running target Pod в namespace jvm-opt и VPA Off. У обоих текущих target контейнеров restartCount=1 после рестарта среды; эту cohort нельзя выдавать за свежую экспериментальную и нельзя использовать для новых измерений без production initialization/preflight.

В живом endpoint найден `jvm_compilation_time_ms_total`. Прочитаны `cpu.max`, `cpu.stat`, `cpu.pressure` каждого контейнера; текущая квота `100000 100000` соответствует 1 CPU на контейнер. Это снимок после восстановления, а не доказательство поведения старых JVM во время завершённой серии. Raw файлы и их SHA сохранены в `docs/evidence/phase-7-instrumentation/availability.json`.

Хотя исходные сериализованные CollectionReport не содержали временных рядов JIT, центральный Prometheus сохранил историю. Для всех десяти опорных запусков с прогревом 160 секунд дополнительно извлечены compilation time, GC pause count/sum, process start time и live threads. Исторические Pod и JVM run ID взяты из исходных audit/operations; текущие имена JVM не подставлялись.

## Как работает извлечение

> [!code]
> `analysis/capture_historical_telemetry.py` проверяет SHA исходных audit/operations, строит точные selectors по namespace/job/pod/jvm_run_id и вызывает read-only query_range через Kubernetes Service proxy. На каждый запуск сохраняются один matrix с пятью метриками и пять age queries: `time() - timestamp(metric)`. Итого 60 исходных ответов плюс receipt с запросами, диапазонами времени, временем извлечения и SHA-256.

Каталог назначения создаётся исключительно новым. Повторный запуск отказывается перезаписывать существующий архив; прерванное извлечение остаётся частичным и явно незавершённым. Таймауты subprocess ограничены. Новых workload запросов или optimizer Jobs программа не создаёт.

> [!theory]
> Query_range выдаёт значения на evaluation grid. Само наличие точки не гарантирует свежий scrape: возможен lookback к предыдущему sample. Поэтому age responses сохранены отдельно. Для оценки прироста счётчика нужны обе доступные, свежие границы и отсутствие reset. Отсутствие GC-series до первого события нельзя молча заменить нулём.

$$\Delta C=C(t_2)-C(t_1),\qquad age(t)=t-t_{scrape}.$$

Формула прироста применима только после проверки принадлежности одной JVM, временных границ и монотонности. Значения на сетке с шагом 5 секунд не позволяют восстановить точное время каждой компиляции или GC pause.

```mermaid
flowchart LR
    A[Оригинальные audit и operations] --> B[Исторические Pod и JVM IDs]
    B --> C[Read-only Prometheus query_range]
    C --> D[60 raw responses + receipt]
    D --> E[Проверка SHA и transport schema]
    E --> F[Следующий шаг: freshness и counters audit]
```

## Статус и границы доказательства

`docs/evidence/phase-7-historical-telemetry/receipt.json` имеет статус **CAPTURED_NOT_YET_AUDITED**. Это означает успешное сохранение ответов, а не пригодность каждого интервала для численного вывода. Проверка source bytes и transport schema не заменяет проверку age, counter resets, полноты и соответствия исходной cohort.

Дополнительные данные извлечены после просмотра исходной серии; они не являются частью заранее замороженного измерительного отчёта. Их следует публиковать как post-hoc evidence с отдельным provenance. Исходные 30 outcomes, правило прогрева и отказ выбора не изменяются.

> [!exam]
> **Вопрос:** теперь можно утверждать, что плохой прогрев вызван JIT?
>
> **Ответ:** нет. Сначала нужно независимо проверить сохранённые дополнительные ряды, затем описать их связь во времени. Даже совпадение роста compilation counter со скачком задержки само по себе не устанавливает причинный механизм. Для этого потребуются более сильные наблюдения или контролируемое вмешательство.
