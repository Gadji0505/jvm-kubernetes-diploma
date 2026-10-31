# Архитектура и алгоритмы

## Разделение компонентов

Система разделяется на математический optimizer engine, целевой Java-сервис, генератор нагрузки, сборщик измерений и Kubernetes actuator. Такое разделение позволяет независимо проверять численные формулы, транспортные контракты и фактическое применение параметров. Реализованы численное ядро, Java workload, генератор нагрузки, Prometheus/Kubernetes adapters, durable actuators, общий online controller и мониторинг. BO-контур прошёл функциональную кампанию на реальном Kubernetes, включая восстановление после сбоев. Сравнительная оценка алгоритмов ещё не завершена.

Модуль domain.py задаёт неизменяемые Configuration, LoadContext и Measurement. SearchSpace обеспечивает дискретизацию и ремонт связанных ограничений; ObjectivePolicy и SLO разделяют предпочтения и обязательные условия. Результат Assessment хранит objective, исходные нормированные составляющие, signed constraints, признак достоверности данных и причины отказа.

## Суррогат и поиск

GaussianProcess.fit копирует обучающие входы, стандартизует отклик и оценивает candidate hyperparameters по evidence. Только успешная факторизация меняет состояние модели. GaussianProcess.predict проверяет форму входа, решает систему с Cholesky и возвращает mean/std в единицах исходного отклика. Существенно отрицательная дисперсия является ошибкой вычислений, а не silently clipped результатом.

Search.maximize поддерживает random, PSO, BFO и hybrid. При использовании в BO score является acquisition, поэтому эти вычисления не считаются физическими испытаниями JVM. Общий generator search_batches приостанавливается до feedback. Конкретный DirectOptimizer использует его для последовательных физических предложений PSO/BFO/hybrid; отдельно поддержаны static и random. Каждая baseline, failure и повторная конфигурация расходует immutable physical budget. Per-row journal сохраняет proposal/region/global coordinates и Measurement либо failure; replay восстанавливает partial batch без новой нагрузки. Внутренний feasibility rank не выдаётся за измеренный objective. Движок и strict CLI configuration проверены unit/HTTP fixtures. Новый Linux image прошёл offline model/journal probe и отдельный actual check Job; реальные direct controller trials и сравнительные cluster эксперименты ещё предстоят.

Для direct CLI добавлена отдельная schema2 envelope, включающая неизменённую schema1 execution policy и DirectOptions. Full-document snapshot/hash сохраняет идентичность настроек; legacy canonical example hash подтверждён фиксированным эталоном. Factory выбирает конкретный BO/direct, общий controller не меняется. Declared direct budget B неизменяем, отдельный requested schedule S допускает частичный запуск при S<=B. Resume сохраняет полный выполненный prefix, recover не предлагает новую нагрузку. Отдельные child-process tests подтверждают5методов и hard-exit recovery;173unit/11целевых CLI HTTP tests/strict0 не подменяют новые cluster measurements. Старые реальные9попыток и исходный crash gap повторно прошли обновлённый read-only audit без изменения raw файлов.

## Online-протокол

OnlineOptimizer поддерживает одну pending-конфигурацию. Ask либо возвращает её, либо предлагает новую initial/remeasure/bayesian точку. Tell принимает только результат соответствующего trial_id. После достоверного наблюдения обновляются история и detector; модели переобучаются перед следующим Bayesian proposal. Невалидная телеметрия сохраняется для аудита, но не обучает surrogate как числовой результат.

Измерение прежней конфигурации выполняется повторно через remeasure, а не извлекается из кэша. Это сохраняет экспериментальный шум. Контекст сравнивается в логарифмическом пространстве; существенное изменение начинает новую epoch. История для fit ограничена history_size, полный audit trail сохраняется.

## Восстановление и границы гарантий

Journal использует process lock, fsync и SHA-256 hash chain JSONL-записей. Fingerprint политики исключает случайное продолжение истории с другими SLO или границами поиска. После перезапуска восстанавливаются pending trial, observations, failure records и состояние drift detector. Повреждённый или усечённый журнал отвергается с сохранением исходного файла.

Эти механизмы не заменяют распределённый lease и сверку живого кластера. Полный controller должен проверить, какая конфигурация фактически применена, какой pod UID обслуживал запросы и относится ли окно метрик к соответствующему trial. Численные unit-тесты не доказывают выполнение этих условий.

## Применение и восстановление ресурсов

Kubernetes adapter проверяет ownership Deployment → ReplicaSet → Pod и фактические container resources. InPlaceActuator хранит durable resource-intent в Deployment annotation и fsynced журнале; применяет изменения ко всей группе, отслеживает allocated status и при частичном отказе восстанавливает прежнюю фактическую конфигурацию. Изменение Xmx или класса QoS требует отдельного RolloutActuator. При rollout предыдущее accepted Pod-only состояние закрепляется в template; rollback не должен случайно возвращать устаревшие template resources. Серверный dry-run канонизирует resource quantities до записи fingerprint.

Single-writer реализован cooperative Kubernetes Lease с монотонными локальными сроками, heartbeat и UID/resourceVersion-conditional writes. Это не строгий server-side fencing произвольно приостановленного клиента. Ограниченные запросы, проверка Lease перед записью и CAS уменьшают область гонок; потеря полномочий оставляет явный recovery-required outcome. Оба актора разделяют operation lock и не допускают одновременных pending rollout/resource intents.

VPA используется как отдельный baseline. Off позволяет получать рекомендации, а активный update mode блокирует собственные акторы в выделенном namespace. Функциональная проверка Recreate подтвердила реальные eviction/admission и фактически применённые requests. После Off ресурсы существующих Pod сами не возвращаются: maintenance reset условно восстанавливает исходный template, архивирует прежние intents и проверяет новые JVM identities. Наличие рекомендации само по себе не считается применением ресурсов или доказательством оптимальности.

## Наблюдаемость и атрибуция процесса

Micrometer Prometheus и OTLP registry получают один JvmIdentity. Resource service.instance.id и point jvm_run_id совпадают с /configuration; Pod UID передаётся независимо. OTLP использует cumulative counters, явные histogram buckets и секунды. Background sender имеет connect/read budgets1s/2s. Collector0.163.1 ограничивает размер входного запроса и memory/batch, сохраняет исходные timestamps и экспортирует application metrics с префиксом otel_.

Источники различаются jobs target, target-otel и otel-collector. Direct и OTLP counters нельзя складывать как независимые события. Из-за step/batch/scrape данные приходят в разные моменты; проверка требует совпадения реальных Pod/JVM labels и допустимого возраста источника, а не точного равенства мгновенных gauges.

Три Grafana dashboard содержат24панели JVM, Kubernetes resources и telemetry pipeline. Квантили рассчитываются после объединения bucket rates; неопределённые значения не заменяются нулями. Серверные задержки не выдаются за end-to-end SLO. Функциональная проверка сопоставляет фактически загруженные panel expressions с исходниками и выполняет все34PromQL-запроса. Дополнительно страницы отрисованы реальным браузером и просмотрены. Обнаруженная SQLite lock проблема Grafana исправлена WAL/Recreate; это ограничение лабораторного одиночного экземпляра, а не production HA решение.

## Проверка реализованной части

### Протокол замкнутого контроллера

OnlineController связывает численное ядро с конкретными Kubernetes/Prometheus clients, генератором новой HTTP-нагрузки и двумя actuator. Отдельный TrialLedger использует состояния begun, applied, measuring, decided и complete. BEGIN содержит planned operation UUID до изменений Kubernetes. Decision сохраняется до принятия/отката; после подтверждения actual-конфигурации сохраняются model tell/fail и terminal event. Повторное открытие согласует разрыв между этими двумя fsync без повторного добавления наблюдения.

При новом точном контексте или эпохе требуется измерить текущую безопасную конфигурацию как baseline. Отсутствие данных и неудовлетворительное качество окна регистрируются отдельно от валидного SLO violation. Первые не создают числового surrogate observation; второе обучает constraints после отката. Принятие валидной пробы требует выполнения SLO и objective не хуже incumbent в том же контексте с заранее объявленным допуском. Этот критерий одного окна не является статистическим доказательством улучшения.

Binding включает Deployment UID, spec с нормализованными шестью управляемыми полями, actual image digest, программу нагрузки, HTTP origins и параметры модели/контроллера. Изменяется общий масштаб интенсивности фиксированной программы; другая форма трафика не смешивается с той же историей по одному среднему RPS. В applied-stage сохраняются actual cohort и restart counts. Изменение группы перед learning может вызвать отдельный durable safety revoke, сохраняя исходное измерение и возвращая safe_before.

Протокольные HTTP тесты проверяют исходную калибровку, initial/Bayesian предложения, оба маршрута изменений, SLO failures, недоступность Prometheus, stop/cancel, VPA interlock, fingerprint и восстановление файлов после applied и durable accept. Это проверка исполнения алгоритма и контрактов транспорта на локальных серверах. Отдельная Kubernetes-кампания и hard-crash E2E представлены в главе4; результаты протокольных fixtures не используются как экспериментальные показатели JVM.

Service endpoint attestation дополнена21окт. Обязательный ServiceRef связывается с закреплёнными Service UID/spec; объединение всех EndpointSlice сверяется с actual Pod UID/IP и HTTP container port до и после нагрузки. Nullable conditions следуют API defaults; идентичные endpoints между slices сворачиваются. Изменение Slice UID/resourceVersion инвалидирует окно. Эти наблюдения по границам не являются packet trace или гарантией равного распределения запросов. Отказ route proof перед learning вызывает durable revoke и workload rollback. Исходный публичный binding сохраняется в ledger (первоначально schema3, после добавления kernel counters — schema4), позволяя reopen даже после удаления Service. Live fa42fdca769d подтвердил read-only TLS/SA/control-plane proof; последующие in-cluster HTTP и hard-crash проверки описаны в главе4.

Контроллер также ограничивает абсолютный шаг каждого параметра относительно текущей safe-конфигурации. Область предложений является выровненным подмножеством глобального дискретного пространства с тем же native reserve; нулевые delta фиксируют оси для абляций. Initial sampling и acquisition работают в локальной области, тогда как признаки GP вычисляются по глобальным границам. В противном случае сдвиг области менял бы смысл координат прежних наблюдений. При исчерпании малого конечного пространства допускается явное повторное физическое измерение; неудача ограниченного sampler в большой области не выдаётся за доказательство полного исчерпания. Перед apply правила шага и actual safe_before проверяются повторно. Сравнение алгоритмов требует одинаково объявленных ограничений и учёта remeasurements у всех методов.

CLI принимает строгую JSON schema с закрытым набором типов и режимами check/new/resume/recover. Новая сессия не перезаписывает существующую, resume проверяет сохранённые config/binding/runtime и восстанавливает незавершённую пробу до новых предложений. Budget задаётся общим числом trial, включая прерывания; recover не запускает нагрузку. Устойчивый лимит технических сбоев сбрасывается только явным событием под Lease с новой baseline. SIGTERM и hard process exit проверены в отдельных процессах с реальными файлами и HTTP transport fixtures, затем отдельно в Kubernetes; уровни доказательств различаются в главе4. Runtime fingerprint включает версии интерпретатора/NumPy/aiohttp и хеш исходников; Linux image/native wheel provenance добавлена отдельной упаковкой: base manifest digest,11hash-locked wheels и startup hash importable Python/native bytes с libc/BLAS settings.

На checkpoint OOM integration regression содержал148Python unit и121HTTP integration tests; strict Pyright завершился без ошибок. После завершающей защиты JSON от overflow/deep nesting повторно прошли7 parser/runtime и3subprocess tests. Java21 Maven verify выполнил19JUnit/HTTP/OTLP tests без failures/errors/skips, в том числе настоящий protobuf receiver и503/recovery. Local JAR→Collector smoke и Kubernetes transport verification подтверждают реальные workload/GC данные и единую process identity. В сохранённом live run SHA-256 JAR внутри обоих Pod совпал с проверенным build artifact.

Логи, raw protocol evidence, Kubernetes events, журналы, manifests и Grafana PNG находятся в docs/evidence. Функциональная готовность отдельных компонентов не доказывает превосходство BO или BFPSO. Функциональный запуск замкнутого контроллера представлен отдельными проверками и главой4. Пререгистрированные сравнительные эксперименты и статистические выводы ещё предстоят.

Linux runner проверен настоящим Kubernetes check Job: actual UID/GID10001, rootfs readonly, projected credentials и bound PVC. После kind archive import выполнено сопоставление Docker/containerd descriptor, rootfs/config/platform на3узлах и регистрация разрешаемой digest alias. Первые два ErrImageNeverPull сохранены в evidence. Успешный offline check подтверждает упаковку и запуск; API/TLS, нагрузка, PVC journal recovery и обучение в этой проверке не выполняются. Три packaging tests дополнительно прошли после общего regression. OOM accounting требует отдельной проверки: неизменность основного JVM процесса не исключает OOM в дочернем процессе.

CgroupMemoryEvents читает точные локальные kernel counters по verified membership/mountinfo и экспортирует их в configuration/Prometheus.25Java tests прошли. Физический Docker fault aedccfb06f14 подтвердил kill child137 при сохранении основной JVM: oom_kill0→1 совпал в kernel, HTTP и Prometheus. Поэтому прежний вывод отсутствия OOM по неизменному restartCount недостаточен. Контроллер Python дополнен exact counters в window/ledger schema4/final safety check; новый pinned Java image развёрнут в kind (Helmrevision5). Исторические OOM0 относятся к более слабой проверке основной container identity.

OOM-счётчики не входят в статическое равенство runtime: их естественное изменение не является resource reconfiguration. При этом window требует их наличия, монотонности и неизменного source/cohort. Applied event сохраняет начальные kernel counters, а перед learning они проверяются повторно, включая recovery после durable accept. In-place interval сверяется с pre-apply counters; новый rollout container с уже произошедшим kill/restart отвергается до нагрузки. Invalid sensor блокирует принятие/измерение, сохраняя возможность rollback. OOM внутри измерительного bracket обучает constraint после rollback; событие после закрытого окна вызывает отдельный safety veto с сохранением исходного valid observation. Это временная атрибуция событий, а не исправление прошлого measurement задним числом.

После OOM integration полный Python regression:148unit+121HTTP/strict0, включая отдельные CLI процессы и file reopen. Новый Java25test build и Docker child fault прошли; новый runner image прошёл offline check. Эти результаты ещё не заменяют live Kubernetes online цикл и сравнительные эксперименты.

### Последовательность функциональной Kubernetes-кампании

Первая интегральная baseline исполнена в настоящем Kubernetes Job через SA/TLS/direct Service/Prometheus:1trial,1observation,0failures, полный durable terminal и независимый replay/raw audit. Подробности и ограничения приведены в главе4. Baseline пока не подтверждает Bayesian exploration или поведение при аварии нового controller.

Следующий live этап подтвердил продолжение тем же runtime/PVC новым процессом: initial и Bayesian предложения действительно измерены, выполнены rollout/rollback/accept, GP получил3реальных observations. Отдельный recover-only не создал новой нагрузки; actual kernel/JVM/resources совпали с durable accepted configuration. Pending-operation recovery после физического crash остаётся отдельным требованием.

Физическая проверка pending-operation recovery также выполнена: главный optimizer container завершился137 после applied/measuring и начала HTTP, затем новый holder после65.311s conservative Lease guard восстановил actual safe state без нового measurement. Отдельный SIGTERM remeasure завершился0 с fsynced interrupted footer. В дальнейшем проверены outage Prometheus Service и Kubernetes group OOM с main CRI OOMKilled137; исходный helper FAIL и независимые physical/recovery proofs сохранены. Кампания завершила9попыток/5observations/4failures без pending; после trial9 восстановлена accepted configuration trial8. Подробные данные и ограничения приведены в главе4. Эти события подтверждают функциональную безопасность в проверенных сценариях, но не преимущество какого-либо алгоритма.


Для schema2 собран отдельный direct runner с source819e2b06... и manifest07b03d4f... . Offline cache/build и rootfs/config/platform на3узлах проверены; actual check Job подтвердил exit0, UID/GID10001, readonly rootfs, projected credentials и прежний Bound PVC UID. Docker и Job вернули одинаковые config/runtime descriptors. Отдельный network=none Linux probe проверил5конкретных моделей и journal reopen без Measurement. Это packaging evidence; authentication к API, traffic/telemetry и физическое обучение этим check не выполняются. Старый image801a... сохранён, исходная phase6 история не переинтерпретируется.


## Контракт наблюдения Job исследовательского исполнителя

Подготовленные30slots сверяютсясsourcepolicyfactory/render и62archivehashes. Отдельныйreconciliationконтрактотличаетdurableintent,APIcreateattempt иactualUIDreceipt. ExistingJobнаблюдаетсяпослеidentity/specпроверок; timeoutнеявляетсяterminal. NotFoundпослеattemptилиreceiptнеразрешаетпересоздание. ПроверенысохранённыереальныеJob/ConfigMap иcorruptedcopies;read-onlyAPIinspectionподтвердилоотсутствиеfirstwarmupJob. Наэтомэтапеproductioninitialization/WALlaunch/full30runexecutorещёнеинтегрированы; контрактысамаисследованиянеисполняют.


## Долговечное состояние исследовательского исполнителя

HostExecutionLedgerиспользуетproductionJournalсfilelock/hashchain/fsync. Bindingсвязываетarchive/protocol/controller/runtime/seal и30sessions. Lifecycleinitialization→ConfigMapintent/attempt/UID→Jobintent/attempt/UID→terminal→auditстрогопоследователен;attemptфиксируетсядоAPIwrite. Replayнеразрешаетповторattempt,cohortreuseилиadvanceбезsafeaudit. Faultснимаетсятолькоприexplicitremediationproof,неудаляяисторию. Testsclose/reopen/byteprefix/binding/unsafeadvanceпроверяютметаданные;actualinitialization/APIlaunchиlagvalidationещётребуютинтеграции. Этонеperformanceрезультатwarmupкампании.


## Адаптер инициализации исследовательских JVM

Подготовленныйslotсвязанчерезarchive/sessionbindingсhostledger. Адаптервызываетproductionpreflight идвеLease/RolloutActuatorоперации192→128MiB,неизменяядругихресурсов. Отдельныеexclusiveoperatorjournals/reports/logsнеперезаписываются. Независимаяпроверкасвязываетdurableterminalactualsnapshotsсreport,двумяновымиcohortsифинальнымAPI/JVM/kernelpreflight;proofSHA/time/identityфиксируютсяledger. Допустимыйlagдотрафика0..60sпроверяетсяпредварительноидолженпроверятьсяпоactualwarmupstartпослеJob. Unitcontractsпроверенынастарыхреальныхoperatorartefactsиnegativecopies;новыевызовыAPIинициализациивэтомэтапеневыполнялись. Полныйsealedfirstslotexecutorиспециализированныйpost-runauditостаютсяследующимgate.
## Контракты новых экспериментальных серий

Для20-run follow-up введён отдельный immutable StudyContract с именем, числом slots и authoritative sessions. Новый header привязывает пять source/runtime/seal hashes и версию transition validator. Завершённый30-slot ledger сохраняется в исходном виде; новый класс повторно использует non-initial transitions и расширяет count-bound initial transition. Дополнительные проверки запрещают повтор container/JVM и object UID между slots. Изменение контракта не допускается при replay существующего журнала.

Независимый initialization auditor принимает явные before/desired configurations и два maintenance policy files. Он сопоставляет raw Pod/JVM snapshots, policy SHA в journal, decoded accepted RolloutIntent, fresh cohort и final kernel preflight. В отличие от прежнего фиксированного1000m proof, ресурсы задаются ожидаемой конфигурацией и сравниваются точно. Source bytes старых helpers не менялись; все30исторических initialization traces прошли новую проверку.2000m transitions на этом этапе проверены только как unit metadata vectors, без live performance claim.

Эти компоненты не заменяют API authorization, live ownership/JAR/image проверки, prospective telemetry и archive gates. Полный driver новой серии ещё требует интеграции и source/runtime seal. Исходный preflight, строящий policy из space с high1500m, должен заменяться explicit-policy чтением для2000m; его ошибку нельзя обходить или объявлять свежестью restarted cohort.
