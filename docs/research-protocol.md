# Протокол основного исследования

Статус: **проект до пилота**, 2026-10-29. Не выдаётся за уже пререгистрированный или выполненный эксперимент. До confirmatory runs фиксируются версия этого файла, configuration hashes, seeds/order, машинный паспорт, первичные endpoints и рассчитанное по пилоту число повторов. Пилотные данные не включаются в подтверждающие оценки.

## Вопросы и гипотезы

Исследуется, способен ли online BO с гибридным acquisition search находить допустимые настройки JVM/Pod с меньшим ресурсным компонентом при соблюдении SLO, чем заранее заданная static конфигурация и прямые эвристические альтернативы. Эффект заранее не предполагается. Нулевой/отрицательный результат остаётся результатом исследования.

Первичная гипотеза: при одинаковом бюджете физических попыток выбранная BO конфигурация уменьшает ресурсный компонент относительно static **на независимой validation load**, сохраняя SLO. Вторичные вопросы: время до допустимого решения, накопленные нарушения/сбои при поиске, disruption при rollout, поведение после изменения контекста и вклад JVM-only/resources-only/joint.

Нельзя объявлять успех только по низкому J внутри поиска: optimizer уже выбирает минимум шумных данных. Цена requests в нашей J — нормированный ресурсный proxy; денежная экономия без тарифа/модели размещения не заявляется.

## Что не считается сравнительными данными

Текущие functional traces static/random/PSO/BFO/hybrid при20RPS/B6 проверяют реализацию и safety. У них BO-selected initial configuration, неодинаковые JVM/cohort states, разные даты и host activity. Они пригодны для audit/math/recovery, но исключены из основной оценки превосходства. Initial safety-stop hybrid сохраняется как initialization error, без выдуманного физического trial или J.

## Пилот до фиксации протокола

1. Подтвердить API/CRI/JAR/source/runtime,3Ready nodes, свободные CPU/RAM, настройки Docker, security/RBAC, VPAOff и single-writer. Экспортировать точный аппаратный/процессный паспорт. Не запускать одновременно пользовательскую нагрузку и другую кампанию.
2. Выбрать initial config из требований к стенду и допустимого пространства **до** сравнительных запусков, не по минимуму прежнего BO. Сохранить обоснование и canonical hash.
3. На одном fixed config изучить несколько arrival rates и workload mixes: CPU, allocation/GC и mixed. Повышать нагрузку последовательными контролируемыми окнами с действующими safety guards. Цель — найти режим, где конфигурации различаются по latency/throttling/GC, а не только воспроизвести лёгкий20RPS случай. Не выбирать режим по тому, какой алгоритм выглядит лучше.
4. Проверить временную стабильность JVM/GC/JIT. Длительности warmup/measurement назначить по пилоту, сохранив нижние границы telemetry rate window и SLO. Сопоставить разные длительности прогрева;40s сами по себе не доказывают стационарность.
5. Из повторов fixed config оценить разброс и зависимость соседних окон. Единица независимого повтора — новая кампания/блок, а не каждый HTTP request и не каждая точка scrape.
6. Проверить end-to-end размер данных и потоковый экспорт на объёме основного бюджета. Legacy logs-based export ограничен64MiB raw/6MiB compressed. Альтернативный streaming exporter проверен на двух реальных сессиях и отдельном80MiB transport corpus (phase-7-stream-large-release-proof.json); до основного исследования дополнительно подтвердить projected объём пилота, свободное место PVC/host и достаточность export timeout. Транспортный корпус не является performance dataset.
7. По наблюдаемому разбросу выбрать число независимых blocks для заранее заданной точности paired effect CI. Сохранить расчёт, минимальный практически значимый эффект и максимум доступных blocks. При недостаточной точности отразить её в выводах; не прекращать сбор после первого удобного p-value.

## Методы, бюджет и стоимость поиска

Основные методы: static, random, direct PSO, direct BFO, direct hybrid, online BO с hybrid acquisition search, VPA baseline в отдельном режиме. Дополнительные абляции BO: EI/UCB и random/PSO/BFO acquisition search. Не смешивать прямой BFO, оплачивающий реальные измерения, с BFO на дешёвой acquisition function.

Предлагаемый до пилота основной бюджет —97физических попыток, population4, swim_steps3. Это не повтор функционального B6. Для hybrid верхняя граница числа оценок до конца четырёх циклов при постоянном контексте:

$$B_4 \le 1+P+4P(1+S+1)=1+4+4\cdot4\cdot5=85.$$

Первый1 — baseline; P — инициализация; внутри цикла оплачиваются PSO, максимум S swim batches и максимум одна dispersal batch. Бюджет97 оставляет оценки после reproduction четвёртого цикла. Конкретное dispersal зависит от seed: его реальное исполнение проверяется отдельно. При reset контекста эта граница не гарантирует те же стадии; это отдельный nonstationary эксперимент.

Физический budget включает baseline, повторы одной конфигурации, failed trial и непринятые candidates. Статус failure не превращается в искусственное J. Initialization/transport failure до proposal учитывается отдельно по фактическим wall time и сбоям, сохраняется в истории и не скрывается новым session. Любой допустимый restart кампании определяется заранее правилами recovery, а не её достигнутым качеством.

Число и стоимость surrogate/acquisition evaluations публикуются отдельно. Для каждого метода фиксируются budget attempts и фактический wall time, включая apply/ready/warmup/drain/rollback/cooldown. Static получает те же измерительные окна, но не искусственные rollout ради равенства времени: различия service disruption являются частью результата. Validation warmup/cohort protocol одинаков для выбранных конфигураций всех методов.

VPA не имеет того же механизма candidate trials: сравнивается при отдельном фиксированном wall-time/traffic budget с записанными recommendations, actual requests/limits и update mode. Его результаты не маскируются под равный direct B97. Совместное управление VPA и optimizer запрещено.

## Блоки и честная инициализация

Каждый block включает все сравниваемые методы при одинаковых нагрузочных параметрах и исходной допустимой конфигурации. Порядок методов случайно переставляется и сохраняется **до** запуска block. Один общий seed фиксирует генерацию traffic/order, отдельные записанные seeds управляют поиском. Число независимых blocks определяется пилотом, не количеством HTTP-запросов.

Перед кампанией восстанавливаются одно и то же исходное состояние приложения, retained data, ресурсы и предписанное состояние JVM. Должны быть доказаны actual spec/status/JVM/kernel и отсутствие pending intent. При обслуживании сохраняются архивы/CAS/Lease и whole-spec binding; произвольные annotation edits не считаются безопасными автоматически.

Сбросы между trial допускаются только по заранее заданной модели применения; влияние rollout на JIT/GC не скрывается. Финальная validation запускается в новых JVM с одинаковым протоколом прогрева независимо от того, как долго optimizer держал выбранную конфигурацию. Сохраняются UID/container/JVM identities до/после каждого окна и фактическое распределение backend-ответов, если оно измеряется. EndpointSlice сам по себе не доказывает равномерную балансировку.

## Режимы и абляции

Stationary: steady arrival profile при фиксированном workload mix. Nonstationary: заранее заданные step/burst/ramp/recovery profiles, моменты и амплитуды переключений независимы от состояния optimizer. Все методы получают одну последовательность смен контекста; adaptation time отсчитывается от фактического изменения нагрузки, не от произвольного начала нового run.

Абляции: JVM-only (заморожены четыре ресурсные оси), resources-only (заморожены Xms/Xmx), joint (шесть осей). Common initial config остаётся допустимым во всех трёх пространствах. SLO/objective weights/limits/cooldown не подгоняются под метод. Нагрузки и seeds подтверждающих запусков не участвуют в выборе конфигураций или настройке алгоритмов по пилоту.

Fault scenarios отдельно: потеря Prometheus/API, OOM, незавершённый rollout, SIGTERM/hard crash, восстановление Lease и журналов. Они оценивают safety/recovery; их latency нельзя смешивать с чистыми stationary окнами без явного протокола.

## Независимая validation и статистика

Выбор incumbent осуществляется только по search data с соблюдением измерительного контракта. Затем замораживаются config и алгоритм, проводится отдельная validation traffic с заранее сохранёнными seeds и одинаковыми warmup/measurement. Validation не передаётся в tell и не используется для повторного выбора кандидата. При отсутствии допустимого incumbent публикуется failure; сохраняется safe fallback и явно различается результат поиска/результат fallback.

Первичный endpoint на block: paired relative difference ресурсного компонента выбранной конфигурации относительно static, **с отдельным указанием SLO success/failure**. Распределение пар и95%CI публикуются вместе; отсутствие SLO success не исключает block из отчёта. Нельзя считать тысячи requests независимыми репликациями алгоритма.

Вторичные endpoints: validation p95/p99/error/drop/goodput; success rate; best-feasible-so-far по физическому budget; cumulative violations; measured requests потерянные при изменениях; wall time, rollout/restarts/OOM; uncertainty calibration/drift detection где применимо. p95 объединённых raw requests пересчитывается из raw data; среднее нескольких p95 не выдаётся за pooled p95.

Метод CI/paired resampling, число resamples, правила missing data, primary/secondary comparisons и поправки для множественных сравнений фиксируются после пилота до confirmatory data. Публикуются raw paired effects и интервалы, а не только p-values. Sensitivity analysis меняет веса/SLO отдельно от primary evaluation и не заменяет выбранный заранее endpoint.

## Доказательства и критерии готовности результата

Для каждого run сохраняются configuration/manifest/source/runtime/image digests, block/method/seed/order, timestamps, initial environment fingerprint, все три WAL, raw HTTP logs, Prometheus windows и actual JVM/kernel/route brackets. Failed attempts и initialization errors не удаляются. Каждый export проверяется по hashes; resume требует byte-exact prefix proofs.

Для каждого сравнения: machine-readable CSV, расчёты с проверяемыми формулами, XLSX, научные графики с единицами/CI и числом независимых blocks, таблица SLO/failure/disruption, отдельные угрозы валидности. Текст выводов должен ссылаться на конкретные артефакты. Финальный R01–R18 audit проверяет основной протокол и результаты, а не только наличие этого документа.

## Pilot checkpoint 1 (не confirmatory data)

MIXED50–800RPS, static independentinitial128/512heap500/1000m512/1024MiB, seed29:155000successes, fixedcohort, audited CPU~0.4cores при800RPS и limit2. Средний CPU не насыщен; падающая latency смешана со временем/JIT/GC, причина не установлена. Следующий пилот должен усилить CPU profile до выбора основного режима; нужны allocation/GC, warmup и independent repeats. Actual request logs291.921258bytes/arrival дают request-only projection~2.27GB дляB97@800RPS/100s, поэтому до main campaign решить storage/archival/retention. Evidence: phase-7-pressure-pilot/pressure-proof.json. Прежние functional traces и этот pilot не включаются в confirmatory estimates.

## Pilot checkpoint 2 (CPU1M)

CPU1000000iterations/allocation0,25–400RPS/staticseed31:77500successes, samecohort, frozen workload headers и independentPromarithmetics проверены. CPU~0.8cores при400RPS из limit2; sustained quota saturation пока не показана. При25RPS подтвержденыzeroGCcounters: percentile не оценивался, а не равен0ms. Следующая bounded calibration — CPU2M/source max2M и200/400/800RPS с сохранением safety failures/partial data. Она не заменяет repeats, GC/warmup и основное сравнение. CPU request-size projection~2.29GB дляB97@800 остаётся сценарием хранения, не измеренной серией.


## Pilot checkpoint 3 (CPU2M)

CPU2M200/400/800RPS:3observations0model failures, последний baseline rejected из-за completion31931/48000=66.5229%. CPUmean1.927553cores, max throttle1; p9592.962ms при dropped16069 не доказывает SLO success. Evidence phase-7-cpu2-pilot/cpu2-proof.json. Новый план allocation/GC: docs/pilot-allocation-plan.md;200RPS и1/4/16MiB, before-results stop rules. Docker restart требует fresh identities/preflight; новых allocation результатов пока нет.


## Pilot checkpoint 4 (ALLOCATION)

ТриstaticB1 sessions1/4/16MiB200RPS, samecohort,60000successes включаяwarmup, всеbaselineaccepted. Independentraw/runtime/frozenheaders/Prometheus/GC/predecessor auditPASS; summary phase-7-allocation-summary.json. CPU0.249/0.258/0.606cores,GCcount increase estimates172.37/682.92/1480.39,GCp99немонотонен. Это калибровка, не независимыеrepeats/оптимизация/confirmatory comparison. Далее scientificexports и fixed-rate variance/warmup protocol.
