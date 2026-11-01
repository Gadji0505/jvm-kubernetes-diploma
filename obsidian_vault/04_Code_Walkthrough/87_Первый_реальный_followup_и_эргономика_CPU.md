---
tags: [experiments, jvm, kubernetes, telemetry, reproducibility]
aliases: [Первый реальный2000m run]
status: verified-single-run
created: 2026-11-01
---

# Первый реальный follow-up и эргономика CPU

Связи: [[86_Исполнитель_20_запусков_и_полный_аудит]], [[85_Телеметрия_до_аудита_и_проверка_архива]], [[81_CPU_limit_и_эргономика_JVM]], [[80_Аналоги_и_проверяемый_вклад]].

## Фактическая единица наблюдения

Выполнен serialized slot1: block1, CPU limit2000m на каждом target Pod, warmup160s, measurement120s, CPU2M400RPS, staticB1/seed3001. Job UID9f9db509-5223-4fb8-956c-e812015ba80d завершён Complete/exit0, runner restarts0. Host process58755 завершился0 после SLOT_AUDITED; повторного create не было.

Перед Job создан actual pre-data seal SHA77303724ff613b96199596eb0b63aa5a3ccbcc80c8e4feef4db06607842b84a с117source/input hashes. Code checkpointbe6312e предшествует seal/Job. Host builds/tests во время измерения не выполнялись.

Production Lease/Rollout pair создала новые JVM через192→128MiB при CPU2000m на обоих шагах. Final heap128/512MiB, memory request/limit512/1024MiB, CPU request500m. Полные config/Pod/JVM/kernel snapshots, accepted intent и operator journals прошли independent initialization audit. Lag от final snapshot до actual warmup start8.594498634338379s.

> [!theory]
> availableProcessors было1 у исходных1000m JVM и стало2 у свежих2000m JVM. Это наблюдённое изменение эргономики, а не предположение из quota. Поэтому intervention называется CPU-limit intervention с возможным изменением JVM ergonomics; результат нельзя приписать исключительно CFS scheduler.

## Измерение и сохранённые данные

| Поле | Фактическое значение |
|---|---:|
|Warmup scheduled/succeeded|64000/64000|
|Measurement scheduled/succeeded|48000/48000|
|Failed/dropped|0/0|
|p95 / p99 HTTP, ms|5.4121857999 /5.7611833977|
|CPU mean, sum2Pod cores|1.4970885703|
|Max Pod throttled-period fraction|0|
|Coverage|1|
|OOM/restarts|0/0|
|Primary max staleness, s|5.8959999084|
|Supplementary max source age, s|4.9440000057|

Это112000успешных arrivals обеих фаз. Два Pod и тысячи запросов не являются независимыми повторностями treatment: пока имеется один deployment-level run.

Supplementary capture завершён до slot_audited:6raw responses, identity/source-age checks, process start consistency, counter monotonicity,120s/60s phase geometry. Wholly missing GC Pods нет. Compilation observed delta1158ms, GC count20, GC sum56ms по двум JVM; observed spans каждой около114.995/114.997s внутри120s window. Эти increments не экстраполируются на границы.

> [!code]
> Primary proof: docs/evidence/phase-7-cpu-followup/01/primary.json. Whole proof:01/audit.json. Supplementary:01/telemetry/{receipt,audit}.json и шесть API responses. Local archive:01/archive/session.tar.gz и roundtrip.json. Host WAL:execution.jsonl,11events после первого slot. slot_audited появился только после всех трёх обязательных gates.

Archive roundtrip сохранил11source files,33111777raw bytes и4264643gzip bytes; CRC/footer и SHA всех восстановленных файлов совпали. Original session и local rehydrated copy сохранены; Git хранит raw session+gzip+proof, redundant restored copy исключена из index и восстанавливается из архива.

## Регрессия и предел вывода

После terminal process триactual-trace tests прошли за0.315s: replay recorded binding/WAL, frozen2000m/120s measurement, prospective capture/archive bindings и prior source chains. Эти tests не создавали новых trials. Для archived-data replay используется записанный seal binding; это не API authorization и не требование запретить будущие postcollection analysis files.

Пройденный SLO одного run не выбирает длительность прогрева и не доказывает преимущество BO/hybrid. Старый отказ warmup selection сохраняется. В новом finite protocol остаются19runs, четыре paired contrasts и все исходные main comparisons/ablations/drift/validation задачи диплома.

> [!exam]
> **Можно ли сравнить5.41ms со старым средним и объявить ускорение?** Нет: это один новый run с другой CPU treatment, другой measurement duration и новым block/seed. Нужны заранее определённые paired contrasts полного нового исследования и учёт разброса.

> [!exam]
> **Compilation1158ms — это1158ms задержки запросов?** Нет. Это приблизительный суммарный elapsed time compiler threads двух JVM на наблюдённых spans. Он не равен HTTP latency, CPU overhead percentage или причинному эффекту JIT.
