---
tags: [experiments, calibration, slo, code, cpu]
aliases: [Почему rejected calibration может оставаться observation]
status: preparation-completed-results-in-note60
created: 2026-10-29
---

# CPU2M калибровка и исходы

Связи: [[57_CPU_профиль_и_новая_лестница]], [[58_CPU_результаты_и_нулевые_GC_события]], [[55_Независимый_baseline_и_пилот_давления]].

## Зачем следующий пилот

В CPU1M серии при400RPS средний суммарный CPU был0.79668cores при quota2cores. Это ещё не показывает насыщения. Новый ограниченный план использует максимальные разрешённые сервисом2000000iterations и200/400/800RPS, staticB3seed37. Состав двух JVM и ресурсы128/512MiB heap,500/1000mCPU,512/1024MiB RAM сохраняются. Каждая ступень имеет40s прогрева и60s измерения; сравнения алгоритмов здесь нет.

Обе реальные API-proxy probes подтвердили CPU/iterations2000000/allocatedBytes0/retainedBytes0. Эти запросы проверяют принятие параметров, их latency не входит в Service dataset. Plan/config/manifest/seal сохранены до создания Job в `docs/evidence/phase-7-cpu2-plan-snapshot.zip`. Canonical config SHA42679400a3e1d2717a1dbc1fc6a92a4093207b3d791bfb62776faec300205360. Доступное физическое место Windows проверено отдельно от виртуального guest df; этот маленький запуск не снимает storage gate для главного исследования.

## Измерение и принятие — разные события

> [!theory]
> Пригодное измерение может показать нарушение SLO. Оно остаётся наблюдением для модели: плохой результат тоже содержит информацию. Непригодная телеметрия или отсутствие окна не должны превращаться в вымышленный objective. Поэтому failed_trials0 само по себе не означает успешный Job или принятую калибровку.

Независимый `scripts/calibration_outcome.py` классифицирует только baseline calibration, без сравнения reference J:

| Категория | Смысл | Model resolution |
|---|---|---|
|accepted|Пригодное окно проходит ограничения|observation|
|slo_rejected|Пригодное окно нарушает хотя бы одно SLO|observation|
|invalid_data|Окно не проходит quality; recorded failure обязателен|failure|
|unmeasured_failure|Measurement отсутствует, явная причина сохранена|failure|
|revoked|Safety veto отменяет принятие|failure|

Формулы вычисляются из исходных counts: $e=N_{failed}/N_{started}$, $c=N_{succeeded}/N_{scheduled}$. Пустой знаменатель даёт консервативные e1/c0 и не создаёт запросов. Quality отдельно проверяет длительность>=30s, started>=100, coverage>=0.95, staleness<=30s; collector selection остаётся строже15s. Constraints: p95<=200ms, e<=0.01, c>=0.99, restarts0/OOM0.

> [!code]
> `classify` возвращает frozen dataclass с availability/validity/feasibility/category/resolution/reasons. Только categoryaccepted означает принятие: даже feasible данные могут быть revoked. В функции нет расчёта J и вызовов production assess. Тесты используют реальное CPU1M окно и отдельно изменённые отрицательные копии; эти копии не являются результатами JVM эксперимента. Полный suite после добавления классификатора:211tests PASS8.178s; strict check0errors.

```mermaid
flowchart TD
  A[Baseline calibration] --> B{Есть Measurement?}
  B -->|нет и есть причина| F[Unmeasured failure]
  B -->|да| Q{Quality пригодно?}
  Q -->|нет| I[Invalid data / model failure]
  Q -->|да| S{SLO соблюдены?}
  S -->|нет| R[SLO rejected / observation]
  S -->|да| K[Accepted / observation]
  K --> V{Safety veto?}
  V -->|да| X[Revoked / failure]
  R --> STOP[Остановить серию; сохранить prefix]
```

Схема показывает обычный ход; veto может также сопровождать непригодные данные и отменяет любое принятие. При первом непринятом baseline controller завершает серию. Аудит обязан сохранить actual prefix, включая последнее отвергнутое окно, а не дорисовывать все3attempts. Baseline route не меняет конфигурацию, поэтому остановка нагрузки не называется ресурсным rollback.

## Что предстоит проверить после запуска

Job/Pod UID и terminal status, raw hashes/quantiles/counts, actual kernel/JVM state, frozen workload headers, независимая Prometheus arithmetic, классификация каждого исхода и правило first rejection stop. Нельзя ослаблять существующий successful-sweep verifier ради PASS остановленной серии. Ascending rate/time/JIT confounding и отсутствие независимых повторов сохраняются даже при полном успехе.

> [!exam]
> Почему Job может завершиться ошибкой при failed_trials0? Если последнее пригодное окно нарушило SLO, модель получила observation, но baseline не принят; controller останавливается с BaselineRejected. Нужно показать отдельно model observations, failures, rejected calibrations и Job status.

Результаты завершённого Job и независимых проверок: [[60_CPU2M_насыщение_и_completion]].
