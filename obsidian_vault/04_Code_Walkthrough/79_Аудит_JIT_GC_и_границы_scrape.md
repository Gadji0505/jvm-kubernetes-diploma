---
tags: [jit, gc, prometheus, audit, experiments, defense]
aliases: [Что доказывают исторические счётчики компиляции]
status: completed-posthoc-numerical-audit
created: 2026-10-31
---

# Аудит JIT GC и границы scrape

Связи: [[78_Историческая_телеметрия_JIT_и_GC]], [[77_Временные_окна_CPU_и_throttling]], [[76_Статистика_прогрева_и_отказ_выбора]].

## Проверенный результат

Независимо проверены все 60 дополнительно извлечённых ответов Prometheus для десяти опорных запусков. Максимальный source age — 4.761 с при исходном quality budget 30 с. Принадлежность исходным Pod UID и JVM run ID подтверждена, process start time постоянен, уменьшений наблюдаемых counters не обнаружено. Сырые ответы и receipt не переписывались.

Программа аудита: `analysis/audit_historical_telemetry.py`. Численные результаты и границы каждой серии: `outputs/historical-telemetry-audit/audit.json`; читаемый отчёт: `report.md`. Пересчёт: `python -m analysis.audit_historical_telemetry`.

## Evaluation time и scrape time

> [!theory]
> Prometheus range query выполняется на сетке evaluation times. В точке может использоваться значение предыдущего scrape. Поэтому сохранены отдельные age queries. Условие «точка есть» не равно условию «значение только что измерено».

Для каждой точки восстанавливается $t_{scrape}=t_{eval}-age$. Значения и age должны иметь одинаковые labels и evaluation grid. Принадлежность одной JVM проверяется одновременно по Pod name, Pod UID и JVM run ID, а не только по имени Deployment.

Семантика lookback: [Prometheus Querying basics](https://prometheus.io/docs/prometheus/latest/querying/basics/#staleness), проверено 2026-10-31.

## Почему прирост не равен полному итогу за 60 секунд

Для запрошенного интервала $[a,b]$ выбираются только реальные scrape timestamps внутри него. Если имеются хотя бы два различных scrape:

$$\Delta C_{obs}=C(t_{last})-C(t_{first}),\qquad a\le t_{first}<t_{last}\le b.$$

В наших измерительных окнах фактически охвачено приблизительно 55 секунд на каждой JVM. Между scrape timestamps не выполняется интерполяция, а прирост не экстраполируется на полные 60 секунд. Суммирование по двум JVM не делает их начала и окончания синхронными; индивидуальные spans сохранены.

> [!code]
> `matrix` проверяет transport schema, конечность чисел, уникальные labels/timestamps и сетку. `audit_reference` сверяет исходный schedule в sealed ZIP, точные selectors, age, UID и монотонность. `observed_increment` выбирает только наблюдаемые source boundaries. При менее чем двух разных scrapes возвращается `delta=null`, а не ноль. Два evaluation points с одним scrape timestamp считаются одним наблюдением; допуск 0.1 мс учитывает float roundoff.

Для GC отсутствие series до первого события сохранено как пропуск. Например, в CPU-запуске 02 две первые evaluation points GC-count отсутствуют, а первое наблюдаемое значение равно 1. Оно не заменено вымышленной начальной парой «нулевой count/нулевая длительность».

## Что наблюдалось внутри измерительных окон

| Нагрузка | Compilation Δ: диапазон по пяти runs, мс | GC count Δ | GC sum Δ, мс |
|---|---:|---:|---:|
|CPU|600–990|8–10|47–66|
|ALLOCATION|559–904|777–983|1500–1873|

Это суммы наблюдаемых приростов двух JVM на их отдельных внутренних spans около 55 с. Это диапазоны пяти deployment-level запусков, а не доверительные интервалы и не полные итоги за 60 с.

Рост compilation counter наблюдается на обеих нагрузках. По [Java 21 CompilationMXBean](https://docs.oracle.com/en/java/javase/21/docs/api/java.management/java/lang/management/CompilationMXBean.html) показатель приблизительный и суммирует elapsed time compiler threads. Он не равен CPU usage и не задаёт процент замедления приложения. По одному его приросту нельзя объявить JVM «непрогретой» или доказать причину скачка p95. Проверено 2026-10-31.

## Научный график

`analysis/plot_reference_diagnostics.py` объединяет независимо проверенные HTTP bins, compiler counter samples и исходные throttle points. `figure_data` проверяет input SHA и совпадение конечного прироста каждой compiler curve с независимым аудитом. На каждой строке графика показаны пять deployment-level runs, обозначенных цветом временного блока.

![Опорные окна после 160 секунд прогрева](../../artifacts/figures/warmup-reference-diagnostics/reference-diagnostics.png)

PNG 300 dpi, SVG и provenance лежат в `artifacts/figures/warmup-reference-diagnostics`. Линии соединяют наблюдаемые точки; сглаживание, придуманные CI и причинные стрелки отсутствуют. Compilation curve отсчитывается от первых удержанных in-window scrapes каждой JVM. Throttle — overlapping 30s rate на сетке 5 с, а не независимые HTTP bins. Шкала p95 различается между нагрузками и подписана; compiler/throttle шкалы одинаковы.

```mermaid
flowchart TD
    A[Sealed schedule и original operations] --> B[Identity и query binding]
    B --> C[Value matrix + age matrix]
    C --> D[Scrape timestamps и monotonicity]
    D --> E[Partial observed increments]
    E --> F[Source-bound scientific figure]
    F --> G[Описательные выводы без причинного утверждения]
```

> [!exam]
> **Вопрос:** compilation counter вырос после 160 секунд. Значит, нужно просто увеличить прогрев?
>
> **Ответ:** такого вывода недостаточно. Рост есть и на ALLOCATION, где исходный критерий устойчивости опорного окна выполнен. Прирост counters не показывает причинное влияние на latency. Исходное правило по-прежнему не выбирает прогрев из-за CPU; следующий протокол должен различать гипотезы и заранее задать новые условия наблюдения и сравнения.
