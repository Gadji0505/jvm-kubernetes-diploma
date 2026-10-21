---
tags: [pso, optimization, experiments, mathematics, code]
aliases: [Как доказать что рой действительно обновляется]
status: live-and-independent-equation-verified
created: 2026-10-21
---

# Физический PSO и уравнения движения

Связи: [[44_Durable_direct_поиск_и_физический_бюджет]], [[42_Поиск_с_ожиданием_реальных_оценок]], [[49_Физический_random_и_валидный_rollback]], [[29_Ограниченный_шаг_и_фиксированные_оси]], [[07_GP_и_гибридный_поиск]].

## Что должно произойти после initial population

Direct PSO выбирает реальные конфигурации, а не точки дешёвой acquisition function. Физический B6 включает baseline1. Оставшийся численный бюджет5 при population2 разбивается на2initial rows,2rows первого velocity update и1row второго update. Последняя популяция усечена бюджетом; недостающая строка не получает вымышленной оценки.

Само наличие двух случайных initial proposals ещё не доказывает исполнение PSO. Поэтому к общей physical trace проверке добавлен отдельный расчёт уравнений движения по реальным observations и глобально нормированным actual configurations.

> [!theory]
> Частица помнит своё лучшее положение и видит лучшее положение среди оценённых частиц. Скорость соединяет инерцию, возвращение к personal best и движение к population best. Это эвристика поиска; она не гарантирует глобальный оптимум за конечный бюджет и не заменяет controller safety.

## Точные формулы реализации

Для частицы $i$ в шестимерном глобальном unit cube:

$$v_i^{new}=\operatorname{clip}_{[-0.25,0.25]}\left(\omega v_i+1.5r_{1,i}\odot(p_i-x_i)+1.5r_{2,i}\odot(g-x_i)\right),$$

$$q_i=\operatorname{clip}_{[0,1]}(x_i+v_i^{new}),\qquad \omega=0.9-0.5n/B_{search}.$$

$r_1,r_2$ — независимые массивы uniform[0,1), по компоненте/частице, а $\odot$ — покомпонентное умножение. $n$ — число уже завершённых population evaluations, не wall time. Initial velocity — uniform[-0.1,0.1]. При $B_{search}=5$ первый update после2feedback имеет $\omega=0.7$, следующий после4feedback —0.5.

Raw $q$ не обязана совпадать с применённой конфигурацией. Проекция на текущую aligned region и дискретную сетку, а также coupling repair дают actual $x^{actual}$. Именно `space.encode(actual_configuration)` возвращается в particle/personal-best state. Иначе модель запоминала бы неисполненные дробные CPU/heap values. Координаты остаются глобальными при изменении region после принятия.

Для valid feasible результата внутренний maximization rank равен $r=1/(1+J)$: меньше J означает больше r. Strict improvement использует `>`; равный rank не заменяет earlier best. Baseline управляет безопасным incumbent, но не является дополнительной частицей initial population. Population best и safe controller incumbent — разные понятия.

```mermaid
flowchart TD
    I[Two initial raw points] --> P[Project and execute actual configurations]
    P --> F[Two durable measured feedback rows]
    F --> B[Personal and population best]
    B --> V[Velocity equation and clipping]
    V --> Q[Next raw points]
    Q --> P
    P --> S[Independent controller accept or rollback]
```

## По строкам ответственности

| Код | Что делает |
|---|---|
|search.py search_batches evaluate|Принимает actual projected points и finite rank, обновляет best строго по завершённым rows|
|Initial rng.random /rng.uniform|Инициализирует положения и скорости в фиксированном порядке RNG|
|PSO while branch|Вычисляет inertia, два random arrays, cognitive/social terms и bounded velocity|
|evaluate positions+velocity|Предлагает raw rows, усекая последнюю batch по оставшемуся budget|
|update_personal|Сохраняет только strictly improved particle states|
|direct.py _raw_point|Держит generator/cursor до получения всех row feedback|
|direct.py _feedback|Возвращает глобальные actual coordinates и internal rank без fabricated Measurement|
|controller.py|Выполняет API/traffic/safety/rollback независимо от PSO internals|

Seed текущего сегмента равен17+baseline_trial_id1×1009=1026; это объявленное правило DirectOptimizer, не обещание одинаковых initial points у random с тем же seed17. Runtime NumPy закреплён; совместимость произвольных будущих RNG версий не предполагается.

## Независимый кинематический аудитор

`scripts/verify_pso_kinematics.py` не вызывает DirectOptimizer, search_batches, maximize или GP. Он читает завершённый export, требует successful feasible single-context trace, получает фактические configuration и независимо проверенный J, воспроизводит RNG/velocity/position/personal/global best уравнения отдельным кодом. Raw proposals сравниваются с сохранёнными координатами с допуском1e-14; исходные file hashes перепроверяются.

Его scope ограничен трассой без failures/невалидных окон/reset. Он не выдаёт успешную проверку такого case за аудит любой аварийной PSO истории. Общий hash-chain/semantic/raw/kernel/route audit выполняется отдельно и раньше. Кинематический proof не заменяет проверку actual desired/status resources и JVM heap в измерительном окне.

Job jvm-optimizer-direct-pso-7-0e, UID6b99d632-e9d7-4388-b0ba-802009c7c4ae завершился за859s:6observations/0failures/6attempts/pendingnull, optimizer exit0/restart0. Экспортированы13source files4897690bytes; readonly helper удалён. Все4800warmup+7200measured HTTPsuccess, failed/dropped0; каждое окно13/13fresh steps/coverage1, exact kernelOOMdelta0/restart0. Generic raw/semantic/quantile/route audit, actual candidate desired/status/JVM heap proof и final API/JVM/kernel proof прошли.

| Trial | Xms/Xmx MiB | CPU req/lim m | RAM req/lim MiB | p95, ms | p99, ms | J | Keep |
|---|---|---|---|---:|---:|---:|---|
|1|192/448|400/1200|448/896|4.117496|8.839035|0.339117496|True|
|2|128/576|350/500|704/1280|3.668205|10.168853|0.418668205|False|
|3|128/320|600/900|768/1280|3.740134|10.648403|0.543740134|False|
|4|128/576|350/500|704/1280|3.636015|11.592985|0.418636015|False|
|5|128/448|500/700|640/1280|3.633715|12.131318|0.453633715|False|
|6|128/576|350/500|704/1280|3.617369|11.435367|0.418617369|False|

Всего4уникальные конфигурации: trials2/4/6 совпадают после дискретной проекции, но это три разных физических окна с новыми measured latency/J. Прежние scores не копируются. Все5candidate прошли rollout и подтверждённый rollback: J хуже safe baseline, хотя у некоторых latency ниже. Final safe остался192/448MiB,400/1200m,448/896MiB с новыми JVM после откатов.

Независимый кинематический расчёт получил ровно те же5raw proposal vectors: maximum coordinate error0.0, initial2rows, update2rows при0.7 и truncated update1row при0.5, segment seed1026. Значит, проверены не только initial random particles, но и движение PSO на настоящем feedback. Auditor tests3PASS0.084s: исходная actual trace; изменение координаты initial/update proposal в копии; изменение initial feedback, меняющее population best. Повреждённые копии отвергаются именно по equation mismatch, original evidence остаётся неизменной. Полный176unit набор PASS6.648s; engine source/image не менялся.

Источники: `docs/evidence/phase-7-direct-pso/{verification.json,direct-physical-proof.json,pso-kinematics-proof.json,direct-windows.csv,actual-target.json}` и original raw hashes. Это functional PSO proof, не превосходство над random/static/BO: baseline ранее оптимизирована BO, бюджет мал, нагрузка20RPS слаба, JVM states и времена различаются.

> [!exam]
> **Почему controller может откатить particle best?** Best означает лучшее из исследованных частиц в данной популяции. Оно может быть хуже безопасной baseline, нарушать SLO или иметь недостоверные данные. Принятие остаётся отдельным решением controller.

> [!exam]
> **Где именно «online», если PSO ждёт batch?** Каждая physical row измеряется и сохраняется немедленно; следующий numerical population update ждёт feedback всех предложенных rows. BO обновляет surrogate после отдельного окна, direct PSO использует другую cadence. Это различие следует учитывать в сравнительном протоколе.
