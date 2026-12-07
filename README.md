# Интеллектуальная оптимизация JVM и Kubernetes

Исследовательская система online Bayesian Optimization и гибридного поиска конфигураций JVM и контейнерных ресурсов. Полное задание: [assignment.txt](docs/assignment.txt), план: [ROADMAP.md](ROADMAP.md), требования: [requirements.md](docs/requirements.md). Текущее состояние и точное действие для продолжения: [STATE.md](STATE.md).

См. [план оставшихся работ](docs/REMAINING_WORK.md) и [матрицу доказательств](docs/evidence-matrix.md).

## Результаты основной части

В [сравнении трёх методов](outputs/core-comparison/summary.json) учтены 108 поисковых попыток, включая 4 сбоя, и 18 отдельных проверочных окон. Во всех 18 окнах выполнены SLO. В трёх блоках медианное снижение взвешенного показателя запросов CPU и памяти для BO с гибридным поиском составило 27,5% относительно фиксированных настроек и 13,2% относительно случайного поиска. Это результат для конкретных весов, нагрузки и стенда. Он не измеряет фактическое потребление или экономию денег.

[Пилот по осям настройки](outputs/axis-pilot/summary.json) содержит один блок, 12 поисковых попыток и 6 отдельных окон с выполнением SLO. Настройка ресурсов и совместная настройка дали одинаковое снижение показателя на 7,5% относительно исходной конфигурации. Дополнительное преимущество совместной настройки не установлено.

## Реализованные компоненты

Java21/Spring Boot target-service выполняет настраиваемую CPU/allocation/retention нагрузку и экспортирует Micrometer/OTLP, JVM identity и точные cgroup v2 memory events. Python engine содержит GP, EI/UCB, PSO/BFO/hybrid acquisition search, общий online controller, Kubernetes/Prometheus adapters, open-loop load generator и durable журналы. InPlaceActuator и RolloutActuator поддерживают rollback и восстановление. Helm/RBAC/QoS, Prometheus, OTel Collector, Grafana и отдельная инфраструктура VPA проверены на лабораторном стенде.

Concrete DirectOptimizer поддерживает static/random/PSO/BFO/hybrid через тот же controller. Он сохраняет каждое предложение, actual region и реальный результат либо failure, восстанавливает partial population и включает baseline/ошибки в immutable physical budget. GP и predicted scores для direct не создаются. Schema1 CLI запускает BO, schema2 envelope — выбранный direct method с immutable budget. Linux-раннер для direct проверен офлайн и в Kubernetes Job; ниже приведены отдельные стендовые проверки методов. [ADR0012](docs/adr/0012-physical-direct-search-protocol.md) фиксирует границы реализации.

## Проверки и запуск

Команды выполняются из корня проекта в PowerShell; пути с пробелами и кириллицей заключаются в кавычки.

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
& './scripts/test.ps1' -PythonExecutable '<путь к Python>' -TypeCheck
& '<путь к Python>' './scripts/check_foundation.py'
```

Нужны Python3.12+ и зависимости из `pyproject.toml`; для target — JDK21/Maven, для контейнерных и кластерных проверок — Docker/Kubernetes. Скрипт тестирования использует локальные dependencies в `.tools/python`, если они установлены. Фактические пути инструментов и ограничения Windows записаны в STATE.

Итоги актуальных и исторических проверок, включая привязку тестов к исходной ревизии и среде, приведены в [STATE](STATE.md) и [матрице доказательств](docs/evidence-matrix.md). Сохранённые логи не заменяют новый прогон на текущей версии.

HTTP fixtures используют реальные loopback clients и файлы с явно синтетическими Kubernetes/Prometheus datasets. Их результаты не являются измерениями производительности JVM. Unit/math tests на аналитических функциях также не доказывают ускорение приложения.

Инструкции компонентов:

- [Java target](src/target-service/README.md) и `scripts/smoke_java.py` для настоящего JAR.
- [CLI и конфигурация](infra/optimizer/README.md): `python -m jvm_optimizer.cli check|new|resume|recover`.
- [Linux runner/Job/PVC](infra/optimizer/CONTAINER.md): pinned image, locked wheels, runtime provenance и export. Новый direct runner прошёл3node CRI attestation, actual check Job и offline model/journal probe5methods; [acceptance](docs/evidence/phase-7-direct-runner-acceptance.json).
- [OTLP/Grafana](infra/monitoring/otel/README.md):3dashboard/24panel/34проверенных PromQL-запроса и просмотренные PNG.
- [VPA](infra/k8s/vpa/README.md): отдельный режим управления ресурсами, TLS и interlock с оптимизатором.

## Правила физической пробы

Общий controller выполняет propose → apply → ready → warmup → measure → assess → accept/rollback → learn. TrialLedger сохраняет decision перед изменением результата, затем согласует model journal и terminal event. Pending операция восстанавливается до новых предложений; `recover` не генерирует нагрузку.

Baseline измеряет текущую безопасную конфигурацию в точном контексте/эпохе. Валидное нарушение SLO может обучать constraints после отката; отсутствующие или несогласованные данные разрешают pending как failure без выдуманного Measurement. Accept требует feasible результата не хуже incumbent в объявленном допуске. Одно такое окно не доказывает статистическое улучшение.

Service UID/spec и EndpointSlice→Pod UID/IP/port проверяются по границам окна. Это не packet trace и не доказательство равномерного распределения нагрузки. Точные kernel counters охватывают apply/warmup/measurement и повторную проверку перед learning; missing/reset/source change запрещают принятие, сохраняя возможность rollback. Отсутствие рестарта JVM само по себе не доказывает отсутствие child OOM.

ChangeLimits ограничивает шаг шести параметров, нулевая delta фиксирует ось для абляции. Координаты GP и direct population остаются глобальными; локальная region ограничивает очередное предложение. Повторная конфигурация получает новый trial ID и новую нагрузку. CPU request означает резервирование/вес, а не фактическое потребление CPU или quota limit.

Binding фиксирует config, workload/image identity, программу трафика, модель и runtime/source/dependency fingerprints. Новая версия engine требует нового image/session; старые журналы не переинтерпретируются. Cooperative Lease предотвращает совместную работу согласованных writers, но не заменяет server-side fencing и не доказывает production HA.

## Архивные реальные результаты стенда

Кластер `jvm-opt` использует kubeconfig `artifacts/runtime/kubeconfig-kind.yaml`, context `kind-jvm-opt`. Его наличие на диске не подтверждает текущую доступность: перед новой работой проверяются Docker, nodes и Pods. `scripts/create_cluster.ps1` проверяет существующий кластер и не пересоздаёт его молча. `scripts/verify_cluster.ps1` проверяет Helm/RBAC/QoS/rules. Fault/actuation команды описаны в соответствующих guides; восстановление старой сессии выполняется её закреплённым runtime.

Функциональная кампания `online-6-5a` завершила9попыток:5observations/4failures/pendingnull. Baseline через ClusterIP Service дала800/800warmup и1200/1200measuredsuccess, p95=3.391ms; initial candidate откатился, Bayesian candidate был принят. Последующие проверки подтвердили физический main-process crash137 и восстановление новым holder после65.311s Lease guard, SIGTERM0, недоступность Prometheus Service с guarded restore и explicit failure-budget reset с новой baseline. История и исходные raw файлы сохранены.

Trial8 принят: Xms192/Xmx448MiB, CPU400/1200m, memory448/896MiB. Trial9 вызвал настоящий Kubernetes group OOM: local victims3/group1 и main CRI OOMKilled137. Контроллер записал ServiceRouteError, не создал Measurement9 и вернул safe8; все2000HTTP requests были успешны, распределение по Pod не измерялось. Исходный helper FAIL на неверном требовании роста local max сохранён; отдельные physical/recovery proofs проверены. Parent-before counter не был снят, поэтому его delta не заявляется. Это архивный результат, текущее состояние API необходимо проверять заново.

Полные факты, ссылки на raw/export/proofs и ограничения: [глава4](thesis/04_experiments_and_results.md). Это функциональная safety campaign, а не статистическое сравнение алгоритмов. Helm defaults не применять поверх managed fields bound истории без завершения/изоляции соответствующей сессии.

## Что ещё необходимо для диплома

Основное сравнение завершено. В расширенной части предстоят повторные блоки по осям настройки, оценка вклада гибридного поиска, испытания при меняющейся нагрузке и сравнение с VPA. Отдельно проверяются чувствительность к весам и порогам SLO и воспроизводимость исторических серий на закреплённых ревизиях.

Для подготовки к защите открой [комплект материалов](docs/DEFENSE_REVIEW.md), [исходные тезисы](docs/defense-core.md) и хранилище `obsidian_vault` с [главной картой](obsidian_vault/00_MOC/00_Главная_Карта_Диплома.md). Курсовые работы служат материалом анализа и не добавляют измерений к основной серии.

Новая physical direct static-сессия проверена отдельно:6attempts/6observations/0failures за645s, одна конфигурация/JVM cohort и6fresh windows. Все4800warmup+7200measured HTTPsuccess,13/13fresh steps в каждом окне, kernelOOMdelta0/restart0.13raw files4647116bytes экспортированы readonly и независимо проверены; [static proof](docs/evidence/phase-7-direct-static/static-proof.json), [CSV](docs/evidence/phase-7-direct-static/static-windows.csv). Разброс p95 2.551–2.803ms при неизменных ресурсах описывает временную вариативность, не преимущество алгоритма. Random physical trace также проверен:6наблюдений/0failures,5реальных rollouts и5rollback по худшему objective,4800+7200success,13/13fresh steps. Final safe восстановлен; [данные](docs/evidence/phase-7-direct-random/direct-physical-proof.json). Это функциональная проверка, не доказательство превосходства метода; PSO physical trace тоже проверен:6observations/0failures,5rollouts+rollback и независимое воспроизведение raw координат с ошибкой0.0; [PSO proof](docs/evidence/phase-7-direct-pso/pso-kinematics-proof.json). BFO также проверен:6observations/0failures, независимые initial/tumble/swim equations совпали с raw trace (ошибка0.0); [BFO proof](docs/evidence/phase-7-direct-bfo/chemotaxis-equations-proof.json). Reproduction/dispersal при B6 не достигнуты; hybrid physical trial завершён через resume той же сессии:6observations/0failures, PSO+BFO equations maxerror0.0 и три byte-exact prefixes исходного отказа проверены; [hybrid proof](docs/evidence/phase-7-direct-hybrid/chemotaxis-equations-proof.json), [continuity](docs/evidence/phase-7-direct-hybrid/continuity-proof.json). Это малые функциональные запуски. Последующее контролируемое сравнение трёх методов описано в разделе «Результаты основной части»; [исследовательский протокол](docs/research-protocol.md) также охватывает запланированное расширение.


Проверенный static XLSX: [static-functional.xlsx](outputs/01a153c8-9e66-71a2-b8f2-5b5701751e73/static-functional.xlsx). Два листа сохраняют6исходных окон и пересчитывают J с отдельными CPU/RAM/latency contributions; все6значений совпали с журналом, изменение веса CPU корректно меняет расчёт без изменения source. Formula error scan/OOXML cached checks и visual QA пройдены; нативный Excel не запускался. Таблица содержит только static, результаты других методов не подставлены.


Потоковый экспорт больших сессий:

```powershell
& '<путь к Python 3.12>' scripts/export_optimizer_stream.py --session direct-hybrid-7-0e --output docs/evidence/next-campaign-stream --provenance docs/evidence/phase-7-direct-runner-import.json
```

Output должен быть новым. После экспорта нужен независимый verify_online_session.py с подходящим runtime evidence. Проверены две реальные сессии и отдельный80MiB transport corpus; [evidence](docs/evidence/phase-7-stream-large-release-proof.json). Этот тест не является JVM benchmark. Legacy logs exporter сохранён; streaming использует bounded chunks, shared locks, receipt/CRC и UID-precondition cleanup.


Пилот давления запущен отдельно от functional traces: [зафиксированный план](docs/pilot-pressure-plan.md), independent initial128/512heap500/1000m512/1024MiB, rates50/100/200/400/800RPS. Baseline применён через production Lease/rollout, без J;199unit checks прошли до нагрузки. Пилот завершён:155000successes/0failures, fixed JVM cohort и независимый Prometheus пересчёт подтверждены;203unit testsPASS. [CSV](docs/evidence/phase-7-pressure-pilot/pressure-pilot.csv), [PNG/SVG и provenance](artifacts/figures/pressure-pilot/provenance.json). При800RPS CPU~0.4cores из limit2; снижение latency смешано с elapsed JVM time. Это не доказательство преимущества метода. На момент пилота давления основной сравнительный протокол ещё не был закреплён.


Отдельный CPU-пилот запущен: [frozen plan](docs/pilot-cpu-plan.md), CPU1000000iterations/allocation0,25–400RPS/staticB5seed31. Actual JVM/kernel/JAR и два per-Pod parameter probes проверены; plan/config ZIP создан до Job. CPU-пилот завершён:77500successes, fixedcohort, independent workload/Prometheus auditPASS. При400RPS CPU~0.8cores из limit2, throttle0 в samples; при25RPS GC events0 и percentile не оценивался. [CSV](docs/evidence/phase-7-cpu-pilot/cpu-pilot.csv), [график](artifacts/figures/cpu-pilot/cpu-pilot.png).207unit checksPASS; source819e неизменён.

CPU2M calibration подготовлена: [план](docs/pilot-cpu2-plan.md), [исходы и обучение](obsidian_vault/04_Code_Walkthrough/59_CPU2M_калибровка_и_исходы.md). Frozen snapshot сохранён до Job; результаты нового пилота ещё не заявлены.

CPU2M завершён с предусмотренным BaselineRejected на800RPS: completion66.52%, p9592.96ms, CPU1.93/2cores. [Данные](docs/evidence/phase-7-cpu2-pilot/cpu2-proof.json), [график](artifacts/figures/cpu2-pilot/cpu2-pilot.png), [разбор](obsidian_vault/04_Code_Walkthrough/60_CPU2M_насыщение_и_completion.md). Это калибровка, не сравнение оптимизаторов.

Allocation calibration1/4/16MiB при200RPS завершена: все3baseline приняты,36000measured successes. [Данные](docs/evidence/phase-7-allocation-summary.json). На этапе калибровки прошли 224 unit-теста. Это не сравнение методов.

[Allocation XLSX](outputs/allocation-analysis/allocation-calibration.xlsx) и [CSV](outputs/allocation-analysis/allocation-calibration.csv):3измерительныхокна, формулы completion/goodput/CPUutil, sourceSHA и проверенныйпересчёт.

[График allocation calibration](artifacts/figures/allocation-pilot/allocation-pilot.png):HTTP/CPU/GCevents/GCp99, exactraw/CSVbinding иprovenance. Fullunit228PASS.

Завершены все 30 запусков проверки прогрева: [целостность коллекции](docs/evidence/phase-7-warmup-collection-integrity.json), [статистический отчёт](outputs/warmup-analysis/report.md), [исходные значения и SHA](outputs/warmup-analysis/statistics.json). Все четыре SLO-rejected окна включены в анализ. Опорные 160 секунд не прошли заранее принятый критерий устойчивости на CPU (медиана разницы половин 23.61% при пороге 5%); длительность прогрева для основного исследования пока не выбрана. Это калибровка измерений, а не сравнение эффективности оптимизаторов.

Дополнительная историческая телеметрия всех десяти опорных запусков независимо проверена: [аудит JIT/GC](outputs/historical-telemetry-audit/report.md), [научный график PNG](artifacts/figures/warmup-reference-diagnostics/reference-diagnostics.png). Сохранены source SHA и фактические scrape boundaries; пропуски GC не заменяются нулями. Compilation counter растёт на обеих нагрузках, что не устанавливает причину колебаний latency и не меняет результат выбора прогрева. Последний полный unit regression: 280 PASS; runtime integration/release audit ещё требуются.

В [ограниченной CPU follow-up серии](docs/cpu-followup-protocol.md) выполнен первый из20planned runs: CPU2000m/warm160s/measure120s,48000measured successes,0failed/dropped/OOM/restarts,p955.412ms. Actual117-file seal, fresh initialization, same-UID Job, primary+prospective telemetry+archive audit PASS. Остались19runs и анализ; одного run недостаточно для сравнительного вывода. [Команды исполнителя](docs/cpu-followup-execution.md). Immutable bundle сохраняет исторический preparation status; текущий допуск связан с отдельным execution seal и live gates.
