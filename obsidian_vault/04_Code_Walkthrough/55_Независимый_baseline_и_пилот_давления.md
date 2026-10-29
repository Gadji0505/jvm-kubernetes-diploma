---
tags: [experiments, pilot, kubernetes, safety, code]
aliases: [Почему нельзя сравнивать всё с найденным BO минимумом]
status: initialization-and-pressure-pilot-completed
created: 2026-10-29
---

# Независимый baseline и пилот давления

Связи: [[54_Потоковый_экспорт_без_ограничения_логов]], [[53_Физический_гибрид_и_непрерывность_истории]], [[52_Обслуживание_и_завершённый_rollout_intent]], [[47_Физический_static_и_неизменная_конфигурация]], [[29_Ограниченный_шаг_и_фиксированные_оси]].

## Что было не так с использованием старой safe-конфигурации

Функциональные direct traces начинались с конфигурации, уже выбранной BO. Это допустимо для проверки apply/rollback и numerical equations, но неудовлетворительно для честного сравнения эффективности с static. Нельзя выбирать static по результатам одного из сравниваемых методов и затем объяснять разницу только алгоритмом.

До новой нагрузки зафиксирована независимая исходная конфигурация из прежнего tracked `infra/optimizer/functional.json`: Xms128/Xmx512MiB, CPU500/1000m, RAM512/1024MiB на Pod. Она не объявляется оптимальной. Между heap maximum и memory limit остаётся512MiB для native/nonheap/прочей памяти; этот запас не гарантирует отсутствие любого OOM.

> [!theory]
> Одинаковая начальная точка не устраняет весь шум, но убирает преимущество, полученное предыдущим поиском. Далее нужны randomized method order, независимые blocks и validation data. Пилот пока определяет диапазон нагрузки и измерительный протокол, не победителя алгоритмов.

## Почему нельзя просто изменить controller.baseline в JSON

`OnlineController.run` при startup восстанавливает rollout intent и требует actual configuration==durable safe configuration. Для новой истории safe — policy.baseline. Если фактический кластер всё ещё192/448/400/1200/448/896, изменение только JSON на128/512/500/1000/512/1024 завершится отказом до измерений. Это сохраняет причинную привязку фактической конфигурации к данным.

Оператор сначала применил выбранные значения через production RolloutActuator и тот же writer Lease. Deployment UID сохранился, обе JVM/Pod identities сменились, restart/kernel OOM counters0. После этого повторный owned preflight подтвердил actual JVM heap, desired/status resources, JAR digest и kernel CPU/memory limits.

## Код явной инициализации

> [!code]
> `scripts/initialize_research_baseline.py`: main проверяет новые artifact paths/apply-vs-recover режим, исходный preflight и terminal writer Jobs/Pods. initialize валидирует desired в SearchSpace, захватывает KubernetesLease, вызывает actor.recover и сверяет actual с preflight/Deployment UID. Затем actor.apply и actor.accept проходят production guard/readiness/CAS; ошибки после apply пытаются выполнить rollback. В Journal записаны research_baseline_initialization/ready, а не controller_measurement или direct_observation.

API доступ выполняется от ограниченного ServiceAccount jvm-optimizer через проверенный TLS. Короткоживущий token и CA-файл размещаются только в ignored runtime и удаляются в finally; их содержимое не печатается. При hard crash штатный durable rollout intent остаётся источником recovery; `--recover` требует существующий Journal и новый report, выполняет actor.recover без выдуманного J и без автоматического нового поиска.

Фактический Journal содержит9events: начало, rollout_trial_begin, пары write_pending/write_confirmed для applying/applied/accepted и готовность. Отдельный report фиксирует no_traffic=True. Операция обслуживания не расходует budget нового pressure-pilot как оптимизаторский trial; её wall time и изменение исходного состояния сохраняются отдельно.

Прежние сессии и их финальная safe-конфигурация не переписаны. Попытка resume старой сессии при новой actual safe-конфигурации должна быть отклонена до восстановления ожидаемого состояния. Новый пилот имеет собственные session/config/history.

## Зафиксированная лестница

План — `docs/pilot-pressure-plan.md`; конфигурация — `infra/optimizer/pilot-pressure.json`. Static budget5, seed29, MIXED allocation1024KiB/block64KiB/cpu_iterations10000/retain0,40s warmup60s measurement, cooldown5s. CLI scales2.5/5/10/20/40 относительно20RPS дают50/100/200/400/800RPS.

$$N_{measure}=60(50+100+200+400+800)=93000,$$
$$N_{warmup}=40(50+100+200+400+800)=62000.$$

Это planned arrivals, не реальные successes. Изменение rate меняет context; ожидается baseline calibration по фактическому контексту. SLO/coverage/completion/freshness и kernel guards сохранены. BaselineRejected или scheduler drops не разрешают уменьшить требования ради красивого полного графика.

Одна возрастающая лестница смешивает rate и время/JIT warmup. Она не доказывает стационарность или variance между независимыми кампаниями. После её аудита нужны фиксированные rates с повторами, другие warmup durations и CPU/allocation профили. Эти решения предшествуют freeze основного confirmatory protocol.

```mermaid
flowchart TD
    A[Независимый baseline из прежнего файла] --> B[Production Lease и rollout]
    B --> C[Actual JVM/JAR/kernel preflight]
    C --> D[Отдельная static pilot session]
    D --> E[50 → 100 → 200 → 400 → 800 RPS]
    E --> F[Terminal export и raw audit]
    F --> G[Выбор следующих пилотов, не победителя метода]
```

## Ресурсы и storage

До пилота Docker VM:12CPU/7966236672bytes RAM,3Ready kind nodes. Три nodes делят одну VM; суммировать их allocatable CPU как независимую физическую мощность нельзя. Host C: примерно39.9GB свободно; guest filesystem сообщает около1TB свободного виртуального объёма. Последнее не гарантирует столько физического места на host. State PVC request1GiB также не является измерением свободного пространства.

При155000planned arrivals оценён порядок160MiB request data, но actual bytes/arrival нужно измерить после экспорта. Для B97/repeats объём может значительно вырасти: до больших кампаний обязательны projected storage, место PV/host и timeout budget. Raw logs нельзя удалять без проверенных архивов и принятой retention policy.

## Что уже проверено и что пока не заявляется

Три regression tests на реальных snapshots/Journal подтверждают новое initial состояние, applying/applied/accepted и отсутствие optimizer measurements; также проверяют frozen schedule и93000planned measured arrivals. Изначально тест не учитывал rollout_write_confirmed; actual Journal изучен, проверка усилена подтверждёнными состояниями, первоначальная диагностика сохранена. Полный unit-набор199PASS7.681s и strict initializer0errors выполнены **до** нагрузки.

Job jvm-optimizer-pressure-pilot-7-1, UIDc51c796e-23b3-492a-a4fa-894c5e7cc32c, создан один раз и подтверждён Running/restart0. Canonical config SHA a74a60e53ecca0a1a59fb64c310ead208b2d1df4c70844bcf4f8095430bd72a9; hashes плана/raw config записаны отдельно до получения результатов. Пока terminal export не проверен, фактические p95/CPU/GC/arrival outcomes не заявляются. Во время нагрузки не запускаются новые host builds/tests; локальный компьютер всё равно имеет фоновые процессы, что остаётся ограничением стенда.

> [!exam]
> **Почему операторское принятие baseline не считается успешной оптимизацией?** Оно подтверждает готовность/применение заранее выбранной конфигурации, без traffic и J. **Можно ли по одному восходящему sweep выбрать число независимых повторов?** Нет: для variance между кампаниями нужны отдельные повторные blocks. Sweep помогает выбрать следующие нагрузки и обнаружить проблему измерительного конвейера.


Завершение: terminal export и actual metrics теперь проверены; результаты и ограничения см. [[56_Результаты_пилота_и_независимые_метрики]].
