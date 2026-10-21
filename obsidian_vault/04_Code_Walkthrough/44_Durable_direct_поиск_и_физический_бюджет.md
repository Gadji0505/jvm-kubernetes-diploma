---
tags: [optimization, replay, pso, bfo, journal, code]
aliases: [Восстановление прямого поиска после аварии]
status: regression-verified-with-retained-timing-failure
created: 2026-10-21
---

# Durable direct поиск и физический бюджет

Связи: [[42_Поиск_с_ожиданием_реальных_оценок]], [[43_Контракт_оптимизатора_и_safety_controller]], [[26_Журнал_решений_контроллера]], [[27_Замкнутый_контроллер_и_границы_пробы]], [[29_Ограниченный_шаг_и_фиксированные_оси]], [[30_CLI_конфигурация_и_возобновление]].

## Конкретные методы и общий controller

`src/optimizer-engine/jvm_optimizer/direct.py` реализует `DirectOptimizer`, соответствующий `TrialOptimizer`. Static повторяет первую явно заданную baseline; random выбирает глобальные случайные координаты; PSO, BFO и hybrid получают кандидатов из `search_batches`. GaussianProcess не создаётся, predicted_mean/predicted_std остаются None. Применение ресурсов, Lease, измерения и rollback выполняет тот же `OnlineController`, что используется для BO.

Это реализованный движок и HTTP-интеграция. На следующем шаге добавлена strict CLI configuration: [[45_Конфигурация_direct_и_общий_CLI]]. Новый Linux image и physical direct trials ещё предстоят. Аналитические unit feedback и синтетические ответы HTTP fixture не являются результатами JVM benchmark.

> [!theory]
> У прямого поиска дорогим действием является физическая проба. Поэтому declared total_trials включает baseline, повторные измерения и ошибки, а число внутренних операций PSO не увеличивает этот бюджет.

$$N_{proposed}=N_{observations}+N_{failures}+\mathbf{1}_{pending}\le B.$$

Бюджет привязан к заголовку журнала. Увеличение при reopen запрещено: оно изменило бы постановку поиска, включая расписание inertia и chemotaxis step. Для следующего эксперимента создаётся новая сессия.

## Feedback и порядок записи

`_raw_point` получает batch и выбирает строку по количеству завершённых feedback. `ask` сохраняет proposal, region и исходные global coordinates до возвращения кандидата. `tell` вычисляет Assessment по Measurement и сохраняет measurement; `fail` записывает причину без численного результата. После durable append `_feedback` обновляет численное состояние. До окончания batch алгоритм ждёт оставшиеся строки.

Пусть $J\ge0$ — измеренная целевая функция, $v=\sum_j\max(0,g_j)$ — сумма нарушений. Внутренний rank:

$$r=\begin{cases}
1/(1+J),&\text{valid и feasible},\\
-v/(1+v),&\text{valid и infeasible},\\
-1,&\text{invalid или execution failure}.
\end{cases}$$

Feasible результат выше infeasible, а valid infeasible выше отсутствующих данных. При переполнении суммы используется конечная граница `nextafter(-1,0)`; иначе IEEE округление могло бы сделать огромное valid violation неотличимым от failure. NaN запрещён. Несколько крайне больших нарушений могут совпасть после saturation — ограничение конечной точности, а не точное упорядочение любых вещественных величин.

> [!code]
> `direct_fitness` направляет поиск. В `direct_observation` записывается Measurement, из которого Assessment пересчитывается при replay. Rank не превращается в выдуманную latency или objective. Accept/rollback остаётся обязанностью общего controller.

## Глобальные координаты и меняющаяся region

Если remembered best хранить в локальных координатах, после принятия ресурсов та же цифра станет означать другой heap/CPU. Для global normalized coordinate $u_i$ сначала вычисляется физическое значение:

$$a_i=L_i+u_i(H_i-L_i).$$

Для локальных bounds $l_i,h_i$:

$$q_i=\operatorname{clip}_{[0,1]}((a_i-l_i)/(h_i-l_i)).$$

При $h_i=l_i$ используется $q_i=0$. `region.decode` округляет на сетку и обеспечивает coupling constraints. Feedback возвращает `space.encode(actual_configuration)` в глобальной системе. Boundary projection может породить одинаковые конфигурации: каждая измеряется заново.

Unit-пример даёт Xms320 при global u=.5; ошибочное применение .5 непосредственно к local region дало бы256. Полностью frozen region проверяется для0,1,.17: возвращается закреплённая конфигурация.

## Детерминированное восстановление

`direct_header` содержит fingerprint space/SLO/objective/options/feedback policy. BO header несовместим с direct header. Shared Proposal понимает direct modes, но BO replay отвергает их даже под корректным BO header.

```mermaid
sequenceDiagram
    participant D as DirectOptimizer
    participant J as Model journal
    participant C as Shared controller
    D->>J: fsync proposal + region + raw point
    D->>C: one pending trial
    C->>C: apply, warmup, measure, assess
    C->>J: tell measurement OR fail reason
    J-->>D: durable result
    D->>D: advance row / population
    Note over D,J: reopen replays feedback, never traffic
```

При reopen `_replay` генерирует численную последовательность от seed. Для proposal сверяет trial ID, epoch, configuration, mode, исходную точку и область. Для результата пересчитывает Assessment и feedback. Завершённые строки не запускают HTTP повторно; pending остаётся pending до reconciliation controller. Hash chain защищает байты, semantic replay дополнительно выявляет корректно перехешированную, но противоречивую историю.

Seed random trial равен `seed + trial_id*1009`. Seed популяционного сегмента равен `seed + baseline_trial_id*1009`. Это детерминированное правило, а не криптографическая независимость seeds. NumPy/runtime фиксируются environment binding; побитовая совместимость любых будущих версий не обещается.

Каждая explicit baseline сбрасывает активную популяцию, сохраняя историю. Любое изменение declared context требует baseline, даже при расстоянии меньше epoch threshold. Большой сдвиг также увеличивает epoch. Feedback разных контекстов не смешивается внутри batch. Поздняя baseline может оставить меньше строк, чем population: физические попытки исполняются до B; неисполненные строки не получают оценок.

## Ошибки и реальные проверки механизма

Карта чтения текущего `direct.py` (номера относятся к этому checkpoint, имена методов устойчивее при изменениях):

| Строка / метод | Что проверить при чтении |
|---|---|
|32 DirectOptions|Frozen typed settings; positive integers, finite floats, population/budget relation|
|58 direct_fitness|Category ordering; overflow и отсутствие numeric Measurement при fail|
|81 project_global|Parent physical value → local coordinate → discrete repaired configuration|
|97 _region /114 _point|Строгая структура journal inputs, six axes и finite unit cube|
|145 __init__|Empty history header либо exact fingerprint; replay errors закрывают file lock|
|183 binding_options|Detached descriptor, включая schema/feedback policy; нет GP|
|186 _check /190 _append|Запрет продолжения после close или неопределённости записи|
|197 epoch_for|Pending context неизменяем; declared context distance определяет epoch increment|
|207 _reset_search|Закрытие generator, очистка только активной популяции, сохранение history|
|214 _raw_point|Deterministic seed, remaining budget, cursor по завершённым строкам|
|234 _candidate|Explicit baseline, immutable static anchor, калибровка нового context|
|254 _accept_proposal|Reset при baseline, один pending, trial counter после durable proposal|
|263 ask|Region и budget validation, идемпотентный pending, запись до исполнения|
|286 _pending|Только точный trial ID получает result|
|293 _feedback|Actual global points и rank; generator.send только после полного batch|
|309 _observation /313 tell|Durable Measurement перед изменением памяти; poison при ошибке feedback|
|325 fail|Текст причины перед продвижением population; отдельный failed_trials|
|335 _replay|Exact event keys, semantic proposal comparison, rebuild actual feedback|
|362 close /context manager|Освобождение generator и Journal при штатном выходе и исключении|

После ошибки append экземпляр становится poisoned: продолжать ask/tell нельзя, нужно reopen. Неопределённость частичной записи разрешает Journal. Тест действительно закрывает journal и вызывает tell: numeric observation не появляется, pending восстанавливается.

Другой тест запускает дочерний интерпретатор: baseline, две строки hybrid population, pending следующей строки, `os._exit(23)`. Родитель проверяет exit23, вновь захватывает файловую блокировку и сравнивает оставшиеся proposals/observations с непрерывным эталоном. Это настоящая авария процесса с аналитическими fixtures, проверяющая восстановление, а не скорость JVM.

168unit PASS6.975s, включая14direct tests; strict Pyright0. Дополнительный независимый row driver сравнивает все25после-baseline candidates каждого PSO/BFO/hybrid с search_batches при global projection, failures и valid infeasible feedback. Совпадают configuration и точный бюджет; это проверяет подключение adapter к алгоритму, а не только replay самого себя. HTTP tests используют настоящие loopback clients/journals/Lease/controller с синтетическими Kubernetes/Prometheus endpoints: пять стратегий, partial-population reopen, Prometheus503 без Measurement, pending rollback без нового traffic, смена контекста. Cluster direct trials ещё не запускались.

Первый полный130HTTP run завершился1failure340.630s: старый frozen-remeasurement test получил2observations вместо3. Все8directHTTP tests прошли. Сохранённые events/model/trials/raw показывают `Runtime snapshots do not bracket offered traffic and drain` в trial2, реальный rollback и отсутствие fabricated Measurement. Точные observed_before/observed_after исходная ошибка не содержала, поэтому причина расхождения часов не установлена. Добавлена диагностика четырёх timestamp в TelemetryError, условие строгости не менялось. Три целевых повтора PASS26.122s; это не доказательство устранения исходной причины. Повтор полного набора PASS130tests347.360s (`phase-7-direct-http-final.txt`). Это подтверждает текущий regression, но не устраняет неопределённость причины первого сбоя. Исходные6файлов178246bytes сохранены с SHA-256 в `docs/evidence/phase-7-direct-http-failure/`, первоначальный FAIL log не перезаписан.

> [!exam]
> **Почему ошибка расходует бюджет без objective?** Попытка уже могла вызвать rollout и деградацию. Её исключение дало бы нестабильному методу дополнительные бесплатные попытки. Отсутствие objective сохраняется явно; внутренний rank лишь направляет поиск.

> [!exam]
> **Нужно сохранять generator в pickle?** Нет. Inputs и реальные результаты позволяют детерминированно восстановить generator, проверить смысл истории и избежать исполнения объектов pickle. Дополнительная работа при reopen — дешёвая численная, без повторной физической нагрузки.

> [!exam]
> **Почему baseline не удаляет неудачные результаты?** Смена условий требует сбросить активную популяцию. Удаление истории скрывало бы расходы и ошибки; журнал сохраняет их для анализа.
