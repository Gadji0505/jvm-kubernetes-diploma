# 4. Экспериментальная проверка и результаты

## 4.1. Среда и границы представленных данных

На данном этапе получены функциональные результаты настоящего стенда, включая baseline, initial и Bayesian online-пробы и recovery-only новым процессом. Сравнительные серии алгоритмов и статистическое доказательство преимущества пока не выполнены. Функциональную работоспособность нельзя отождествлять с эффективностью выбранной стратегии поиска.

Стенд использует Docker Desktop и собственный kind-кластер jvm-opt: один control-plane и два worker, Kubernetes1.36.4. Два экземпляра Java21/Spring Boot3.5.16 target размещены на разных worker. Мониторинг содержит Prometheus3.15.0, Grafana13.2.4 и OpenTelemetry Collector0.163.1. VPA оставлен в режиме Off, исключая конкурирующее изменение ресурсов. После обновления target Helm release имеет revision5.

Target image закреплён digest0d60df22ce4eeb272af0ff5d66d539a6284e49347d854ebb2666caf9580047c3; SHA-256 JAR7d6964c3e62e585d6f13e420704d324c2d5afcc980be3f99d3d70ac195ba4350 совпал с файлом внутри обоих Pod. Optimizer image закреплён digest801a35225136223331e0e7d5a0b6165da0b6f793c8b0f0e7d77cc766cfe966eb. Его Python3.12.14/NumPy2.3.5/aiohttp3.14.5 и все11 wheels зафиксированы версиями и хешами. Runtime source SHA начинается9f0ad38e; полный descriptor, native dependency fingerprint и преобразование Docker/containerd references сохранены в evidence.

Оптимизатор работает отдельным непривилегированным Job с read-only root filesystem и собственной ServiceAccount. Он обращается к Kubernetes API по HTTPS с проверкой CA и projected token, к target — через обычный ClusterIP Service, к Prometheus — по внутреннему Service. Host port-forward и loopback proxy в данной пробе не используются. PersistentVolumeClaim jvm-optimizer-state сохраняет три журнала и request logs между процессами. Local-path storage не обеспечивает сохранность при потере узла или удалении кластера.

## 4.2. Предварительно заданный функциональный протокол

Профиль infra/optimizer/functional.json записан до первого online измерения. Нагрузка детерминированная open-loop20RPS:40s warmup и60s measure, MIXED allocation1MiB/request, block64KiB и10000CPU iterations. Ограничения: p95≤200ms, error fraction≤1%, completion≥99%, coverage≥95%, не менее100started requests и отсутствие kernel OOM kills/restarts в проверяемом интервале. Requests, limits и heap baseline на контейнер: CPU500m/1000m, memory512Mi/1024Mi, Xms128Mi/Xmx512Mi; QoS Burstable.

Для быстрого исполнения путей baseline→initial→Bayesian в функциональном профиле initial_points=2, history_size=16 и acquisition budget64/population8. Это параметры smoke-проверки, а не сравнительного исследования. Основной example профиль имеет initial_points6 и больший acquisition budget. Первый Job получил общий budget1, поэтому выполнил только baseline; продолжение должно использовать ту же сессию и увеличенный общий бюджет без повторного счёта уже выполненной пробы.

Валидируются Deployment/Pod/container/JVM identities и точное соответствие Service EndpointSlice cohort до и после нагрузки. Такое соответствие подтверждает допустимое множество backend, но не равномерность распределения запросов по Pod. При keep-alive и низкой интенсивности peak_inflight в этой пробе равен1; утверждение об одинаковой нагрузке на оба backend не делается.

## 4.3. Физическая проверка OOM sensor

Отдельный fault test aedccfb06f14 выполнен в собственном Docker-контейнере с512MiB memory limit и отключённым swap. Child Java process выделял и трогал direct memory; его oom_score_adj был повышен до1000, memory.oom.group оставлен0. Child завершился с137, основная target JVM сохранила UUID и restartCount0. Kernel memory.events.local.oom_kill, HTTP configuration и Prometheus counter согласованно изменились0→1. Memory max events вырос до41; это другой показатель, не количество убитых процессов.

Результат опровергает достаточность прежней проверки OOM только по restartCount. После исправления Python вычисляет exact per-cgroup delta, сохраняет начальные counters в TrialLedger schema4 и проверяет их перед learning/recovery. В протокольных HTTP/file tests проверены OOM при resize/startup/traffic, missing sensor, событие после окна и reopening durable accept. Эти тесты исполняют реальные транспортные контракты, но их synthetic performance fixtures не включаются в результаты JVM. Сам Docker fault пока не является Kubernetes fault/recovery E2E.

## 4.4. Первая настоящая online baseline

Job jvm-optimizer-online-6-5a-new завершился сexit0 за110s. CLI сообщил total_attempts1, observations1, failed_trials0, pending_trial=null. Trial1 с mode=baseline принят; изменения шести параметров в этой пробе не выполнялись. Полученные значения:

| Показатель | Значение |
|---|---:|
| Warmup scheduled/succeeded |800/800|
| Measured scheduled/started/succeeded |1200/1200/1200|
| Failed/dropped requests |0/0|
| End-to-end p95 |3.391ms|
| End-to-end p99 |10.189ms|
| Fresh complete telemetry steps |13/13|
| Максимальный наблюдённый возраст источника |5.307s|
| Средняя сумма CPU usage |0.0881cores|
| Максимум суммы sampled working sets |524.938MiB|
| Максимум суммы sampled heap usage |128.331MiB|
| GC histogram p99 |12.373ms|
| Kernel OOM kill delta / restarts |0/0|

Quantiles end-to-end рассчитаны по latency от намеченного arrival, включая задержку планирования клиента. GC p99 получен интерполяцией cumulative histogram и не является тем же распределением, что end-to-end latency. Memory/heap maxima относятся к13sampled points с шагом5s, а не к недоступному непрерывному максимуму. CPU usage не подменяет requests/limits и не используется как цена выделенных ресурсов.

Журналы и все2000request records выгружены из PVC через отдельный tokenless readonly Pod. Export содержит8исходных файлов/734783bytes и manifest с SHA-256; exporter удалён, PVC сохранён. Независимый verifier повторно проверил три hash chains и semantic replay, пересчитал counts/p95/p99 из raw requests, сопоставил kernel delta и route brackets и подтвердил неизменность исходных bytes. Первый verifier ошибочно сравнил весь RouteProof, включая разные времена до/после; исправлена именно проверка audit tool: Service/Slice/endpoints равны, timestamps упорядочены и охватывают нагрузку. Сам live trial не перезапускался и его результаты не менялись.

Основные evidence: docs/evidence/phase-6-online-baseline/, phase-6-online-new-result.txt, phase-6-online-new-pod.json, phase-6-oom-target-live-sensor.json, phase-6-oom-cluster-validation.json. Дополнительно прошли22cluster/RBAC/Helm checks. Python regression до этой пробы:148unit+121HTTP/strict0; Java25tests без failures/errors/skips.

## 4.5. Продолжение сессии и реальное Bayesian предложение

Новый Job jvm-optimizer-online-6-5b-resume загрузил прежнюю сессию из того же PVC и получил общий budget3. За4m40s он добавил ровно2пробы: initial и bayesian; исходная baseline не повторялась. Итого3observations,0technical failures, pending отсутствует. Старые bytes всех трёх journals сохранились как точный prefix; configuration и первоначальный request log не изменились.

| Trial/mode | Xms/XmxMiB | CPU request/limitm | Memory request/limitMiB | p95ms | Objective | Принятие |
|---|---|---|---|---:|---:|---|
|1baseline|128/512|500/1000|512/1024|3.391|0.403391|да|
|2initial|128/640|600/600|704/1280|4.241|0.519241|нет, rollback|
|3bayesian|192/512|450/1000|512/1024|3.835|0.383835|да|

Каждая новая проба содержала собственные800warmup и1200measured successful requests,13/13freshtelemetry points и kernel killdelta/restarts0. Trial2 нарушений SLO не имел, но objective оказался хуже incumbent; его валидное наблюдение осталось в модели. Trial3 использовал GP, обученный на двух реальных observations, с persisted predicted mean0.4564343661/std0.0577171824; actual objective получен0.3838353245. Все measurements, raw requests и objective независимо сверены.

Принятие trial3 обусловлено определением objective: уменьшение CPU request500→450m перевесило рост p95. Это не улучшение latency: p95 увеличился3.391→3.835ms; также нельзя считать CPU requests измеренным usage. Третий trial действительно применён: independent API/JVM/kernel verifier подтвердил Xms192/Xmx512, CPU450/1000m иmemory512/1024MiB на обоих Pod. Новые JVM запускались через реальные rollouts; trial2 был откатан до выбора trial3.

Отдельный новый Job recover завершился0 и не добавил trials, observations или request data. Model/trial/config/request bytes сохранились; operations только дополнился lifecycle events. Это подтверждает продолжение завершённой истории и actual safe state, но ещё не pending-operation recovery после физической аварии.

Экспорт защищён проверкой terminal writer Jobs/Pods и read-only shared journal locks. Попытка export при активном writer реально отклонена без создания helper/output; locked baseline export оказался byte-identical исходному архиву. Полный resumed export содержит10файлов/2362350bytes; exporter удалён, PVC сохранён. Источники: phase-6-online-three-trials/, phase-6-online-resume-prefix-proof.json и phase-6-online-recover-no-traffic-proof.json.

## 4.6. Физический сбой процесса и восстановление pending trial

В trial4 Bayesian controller применил через rollout candidate(Xms256,Xmx576,CPUrequest450,CPUlimit1000,memoryrequest576,memorylimit768). После появления27сохранённых HTTP warmup records главный optimizer container намеренно остановлен CRI timeout0. Проверены Pod/Job UID, containerID, image и node/CRI labels. Главный процесс завершился137; JobFailed и restart0 подтверждены. Это процессная авария оптимизатора, а не kernel OOM Java workload.

Снимок PVC сразу после сбоя содержит pending trial4 в measuring без decision,3старых observations,0failed records и request prefix без summary/interrupted footer. Такой префикс не даёт полного измерения; число сохранившихся records не равно гарантированному количеству всех выполненных запросов, поскольку buffering может потерять хвост при SIGKILL. Ни прогноз GP, ни короткий percentile не использованы вместо отсутствующего результата.

Новый recover process сохранил старый Lease UID и не захватил его принудительно. Ожидание перед acquisition составило65.311s при duration60+safety5; leaseTransitions26→27. Реализация отсчитывает неизменность spec монотонными часами, независимо от доверия к wall-clock expiry. Полная recovery Job завершилась0 за88s: total_attempts4, observations3, failed_trials1, pendingnull, new_attempts0. Отсутствующий measurement оформлен как interrupted_before_durable_decision. Независимые API/JVM/kernel проверки подтвердили actual safe_before192/512MiB,450/1000m,512/1024MiB. Все исходные bytes/prefixes, включая partial request log, сохранены; recovery нагрузки не создала.

Следующий trial5 был periodic remeasure той же принятой конфигурации. После начала новой HTTP нагрузки главный Linux Python PID1 получил SIGTERM. Процесс сам завершил bounded recovery и fsynced interrupted log, освободил Lease и вышел0 со statusstopped. Итог:5attempts,3observations,2failed records, pending отсутствует. Эта проверка подтверждает graceful signal path и сохранение safe state, но не нетривиальный rollback изменённого candidate: remeasure предлагал те же параметры. Изменённый candidate действительно возвращён в предыдущей hard-crash проверке.

Источники: phase-6-online-crash-pending/, phase-6-online-crash-recovered/, phase-6-online-crash-recovery-proof.json, phase-6-online-term-stopped/ и phase-6-online-term-proof.json. Code137 сам по себе не является доказательством OOM; здесь подтверждён намеренный CRI SIGKILL. Cooperative Lease не следует трактовать как server-side fencing любого stale process.

## 4.7. Недоступность API Prometheus и persistent failure budget

В trial6 реальный rollout применил Xms256/Xmx576MiB, CPU500/1100m иmemory448/1024MiB. После начала нагрузки проверенный UID/RV patch временно лишил Prometheus Service готовых backend. Недоступность подтверждена запросом из driver Pod и отсутствием EndpointSlice backends. Prometheus процесс и scraping продолжали работать; это проверка Service transport outage, а не остановки сервера мониторинга.

Зафиксированная недоступность до exact selector restore составила128.301s. Все800warmup и1200measured HTTP requests были успешны, но controller получил PrometheusError после bounded retry. Шестая проба не получила measurement/objective и не стала observation GP. Выполнен rollback к принятой конфигурации192/512MiB,450/1000m,512/1024MiB, подтверждённый отдельно через API/JVM/kernel. Исходный Service selector восстановлен; UID и процесс Prometheus сохранились. Доказательства: phase-6-online-prom-outage.json, phase-6-online-prom-failed/ иphase-6-online-prom-proof.json.

Три последовательных failures4–6 исчерпали limit3. Новый resume Job с TOTAL7 без reset отказался до proposal и HTTP: Persisted consecutive failure budget exhausted. Model/trial/config/raw request bytes не изменились; lifecycle operations добавлены. Итог6attempts/3observations/3failures. Следовательно, обычный перезапуск не обходит лимит. Явный reset с новым baseline проверен отдельно в разделе4.8. Backup helper дополнительно усилен atomic replace после fsync; guards проверены отдельно после fault execution и не приписываются более раннему воздействию.

## 4.8. Продолжение после явного сброса лимита

Отдельный resume Job с TOTAL7 и explicit reset завершился0 за110s. Durable marker after_trial6 сохранён до новой baseline7. Прежние3observations и3failures остались в журналах; итог7attempts/4observations/3failures/pendingnull. Все старые prefixes сохранены, raw requests/configuration byte-identical. Новая калибровка использует actual safe192/512MiB,450/1000m,512/1024MiB; она не сбрасывает ресурсы к исходным Helm values.

Baseline7 содержит800warmup+1200measured successful HTTP,13/13fresh steps, kernelOOMdelta0/restarts0; p95=2.989354ms, p99=4.433129ms. Независимые replay/raw и API/JVM/kernel проверки пройдены. Это новое наблюдение того же параметрического состояния в другом временном окне; разницу с trial3 нельзя трактовать как эффект алгоритма. Источники: phase-6-online-budget-reset/ иphase-6-online-budget-reset-proof.json. Обычный resume без explicit reset ранее не создавал proposal или нагрузку.

## 4.9. Реальный OOM в Kubernetes

Trial8 завершился валидным Bayesian observation и принял192/448MiB,400/1200m,448/896MiB. Две подготовительные попытки helper отказались до воздействия: на форме имени pinned image и на завершившемся warmup. Они сохранены с fault_requestedFalse; trial8 не переписан в несуществующую неудачу. Во время preflight происходил operator exec/staging, поэтому проба не является benchmark без вмешательств.

В trial9 применён candidate192/256MiB,250/1300m,384/1280MiB. Во время warmup запущен ограниченный child allocator внутри проверенного target container с memory.oom.group1 иswap0. Watcher сохранил local oom_kill0→3 иoom_group_kill0→1; old main CRI container завершился137 с reasonOOMKilled. Отдельно сохранены UID/containerID/owner chain. Это kernel OOM workload, а не намеренный SIGKILL optimizer.

Local max/oom контейнера остались0; в parent Pod cgroup после воздействия прочитаны max32/oom1 иmemory.max1280MiB. Данные согласуются с hierarchical limit; parent before counters не сохранены, их дельта не заявляется. Helper ошибочно требовал local max growth и сохранил FAIL. Проверка исправлена по семантике Linux; physical proof составлен из сохранённых raw counters и независимого old CRI inspect, без замены исходного отчёта.

Все2000HTTP requests, включая warmup, получили success; распределение между Pod не измерено. Controller отклонил окно с ServiceRouteError из-за изменения Service/EndpointSlice: measurement9 иobservation9 отсутствуют. Фактический rollback к safe trial8 подтверждён API/JVM/kernel на двух новых Pod. Итог9attempts/5observations/4failures/pendingnull. Старые prefixes/raw files сохранены; faulted Pod иtemporary class отсутствуют. Источники: phase-6-online-kube-oom-physical-proof.json, phase-6-online-kube-oom-recovery-proof.json иphase-6-online-kube-oom-recovered/.

## 4.10. Интерпретация и ограничения

Проверка подтверждает совместное исполнение CLI, real Service traffic, SA/TLS Kubernetes access, свежей JVM/cgroups telemetry, durable ledger, реального initial/Bayesian поиска, rollback и принятия новой конфигурации с меньшим CPU request. Она не подтверждает устойчивую экономию, качество калибровки posterior GP, способность справляться с нестационарной нагрузкой, все виды отказа Prometheus/узлов/control plane или превосходство над static/random/direct/VPA baselines. Для этих утверждений необходимы самостоятельные измерения.

Один короткий trial при20RPS не даёт доверительного интервала превосходства. Оба worker разделяют Docker VM и физический host; фоновые процессы и cache/JIT/GC состояния могут влиять на результат. Service proof не измеряет баланс backend. Warmup40s выбран как функциональный протокол, а не доказанная для всех нагрузок граница стационарности. Сравнительный эксперимент должен заранее определить бюджеты/контексты/seeds/reset protocol, одинаковые физические пробы и независимую validation load, после чего учитывать все успешные и неуспешные попытки.

## 4.11. Реальные повторные измерения static

Отдельная schema2 сессия direct-static-7-0e использовала новый pinned runner07b03.../source819e... и тот же физический протокол40s warmup/60s measurement/20RPS. Actual baseline прочитана из двух owned Pod через API/JVM/kernel: Xms192/Xmx448MiB,CPU400/1200m,memory448/896MiB. Это состояние после прежней BO кампании, а не возврат к первоначальным Helm values. VPAOff и отсутствие другого writer проверены перед запуском.

Job UIDf04385bc-be3c-4503-9835-730ba9c634c0 завершился за645s с exit0/restart0:6attempts/6observations/0failures/pendingnull. Первая проба — baseline, остальные5 — static; все шесть сохраняют одну конфигурацию и тот же JVM cohort, но имеют отдельные новые окна/сырые request logs. В каждом окне800warmup и1200measured requests успешны, failed/dropped0; суммарно4800+7200success. Prometheus дала13/13fresh steps/coverage1 для каждой пробы; exact kernel delta0/restarts0. Readonly shared-lock export сохранил13files4647116bytes, helper удалён. Independent replay/raw/quantile/kernel/route audit и final API/JVM/kernel proof прошли.

| Trial | Mode | p95, ms | p99, ms | J | Keep |
|---|---|---:|---:|---:|---|
|1|baseline|2.802639|3.892840|0.337802639|True|
|2|static|2.772007|3.593285|0.337772007|True|
|3|static|2.668029|3.326889|0.337668029|True|
|4|static|2.690184|3.677712|0.337690184|False|
|5|static|2.649367|3.744402|0.337649367|True|
|6|static|2.550970|3.430982|0.337550970|True|

Стоимость ресурсов в нормированной функции постоянна0.335; $J=0.335+0.001L_{95}$. Проба4 валидна, но не улучшает incumbent3: keep=False не удаляет observation и не означает технический failure. Поскольку candidate=safe_before, фактические параметры при этом не меняются. Различия p95 отражают временную вариативность при одинаковой конфигурации; они не являются выигрышем алгоритма. Шесть окон одного процесса не считаются независимыми seeds, а static functional trace не является сравнением с предыдущей BO сессией.

Полные источники: docs/evidence/phase-7-direct-static/{verification.json,static-proof.json,static-windows.csv,actual-target.json} и export-manifest.json с original raw hashes. GP/predictions в direct binding отсутствуют. Реальные random/PSO/BFO/hybrid trials и пререгистрированная сравнительная кампания ещё предстоят.

## 4.12. Реальные предложения random и отклонение по objective

Следующая отдельная сессия direct-random-7-0e завершилась за820s:6attempts/6observations/0failures/pendingnull, optimizer exit0/restart0. Fresh preflight подтвердил исходную safe-конфигурацию после static, owned workload/kernel/JAR, VPAOff и отсутствие другого writer. Сохранены fixed B6/pop2/seed17/full40s warmup60s measurement20RPS и тот же pinned source/image; старая BO история не продолжалась.

| Trial | Xms/Xmx MiB | CPU req/lim m | RAM req/lim MiB | p95, ms | J | Keep |
|---|---|---|---|---:|---:|---|
|1|192/448|400/1200|448/896|2.686440|0.337686440|True|
|2|128/640|600/600|704/1280|3.610056|0.518610056|False|
|3|256/384|450/600|704/1408|3.554995|0.458554995|False|
|4|256/384|500/1400|832/1536|4.153659|0.529153659|False|
|5|192/640|500/1500|448/1536|3.757104|0.378757104|False|
|6|256/448|450/900|704/896|3.778615|0.458778615|False|

Все5random candidates реально применены через rollout и измерены. Они не улучшили incumbent objective, поэтому выполнены5подтверждённых rollback. Это валидные negative outcomes, а не технические failures: все наблюдения сохранены. Final Pod/JVM/kernel proof подтвердил baseline192/448MiB,400/1200m,448/896MiB после последнего rollback.

Каждое окно содержит800warmup+1200measured successes, failed/dropped0,13/13fresh steps/coverage1, exact kernelOOMdelta0/restarts0. Всего4800+7200успешных запросов. Readonly shared-lock export сохранил13files4991386bytes, helper удалён. Generic independent raw/replay/quantile/kernel/route audit и дополнительная сверка candidate heap/desired/status resources по обоим Pod до/после каждого окна прошли. GP/predictions отсутствуют. Источники: docs/evidence/phase-7-direct-random/{verification.json,direct-physical-proof.json,direct-windows.csv,actual-target.json} и raw hashes в export-manifest.json.

Baseline уже выбрана прежней BO кампанией; слабая нагрузка20RPS и шесть попыток не являются пререгистрированным сравнением. У static горячие неизменные JVM, у random новые процессы после rollout;40s warmup не доказывает равенство JIT/GC состояния. Поэтому ноль принятых случайных candidates здесь не устанавливает превосходство BO/static и не заменяет последующие repeats/seeds/reset/validation эксперименты.

Параллельно на host создавался XLSX предшествующей static-сессии. Эта фоновая работа дополнительно ограничивает интерпретацию latency как изолированной производительности; functional trace подтверждает исполнение протокола, а не сравнительную эффективность.

## 4.13. Физический PSO и независимая проверка его движения

Отдельная direct-pso-7-0e сессия завершилась за859s:6attempts/6observations/0failures/pendingnull, optimizer exit0/restart0. Сохранены pinned image/source, B6/pop2/seed17 и40s warmup60s measurement20RPS. Fresh baseline прочитана после предыдущих rollback:192/448MiB,400/1200m,448/896MiB. Каждое окно имеет800warmup+1200measured successes, dropped/failed0,13/13fresh steps/coverage1, exact kernelOOMdelta0/restarts0.

| Trial | Xms/Xmx MiB | CPU req/lim m | RAM req/lim MiB | p95, ms | J | Keep |
|---|---|---|---|---:|---:|---|
|1|192/448|400/1200|448/896|4.117496|0.339117496|True|
|2|128/576|350/500|704/1280|3.668205|0.418668205|False|
|3|128/320|600/900|768/1280|3.740134|0.543740134|False|
|4|128/576|350/500|704/1280|3.636015|0.418636015|False|
|5|128/448|500/700|640/1280|3.633715|0.453633715|False|
|6|128/576|350/500|704/1280|3.617369|0.418617369|False|

Все5candidate физически применены и откатились по худшей J, исходная safe-конфигурация восстановлена и проверена через API/JVM/kernel. У trials2/4/6 одна дискретная конфигурация, но отдельные новые окна/latency/J; такие повторы расходуют бюджет. Снижение latency относительно baseline не означает улучшение общей функции, учитывающей requests.

После generic independent raw/replay/quantile/kernel/route и candidate-state audit выполнена отдельная проверка PSO equations без вызова DirectOptimizer/search_batches/maximize. Она использует реальные global encoded actual configurations и проверенный objective. Пять population evaluations воспроизведены как initial2, update2 с inertia0.7, update1 с inertia0.5; seed1026 и maximum raw coordinate error0.0. Baseline включена в физический B6, но не является дополнительной частицей. Следовательно, проверено движение после initial population, а не только random initialization.

Три регрессионные проверки аудитора прошли: реальная trace и обнаружение намеренно изменённых initial/update coordinates и feedback в копиях. Полный unit набор176PASS6.648s. Readonly export сохранил13source files4897690bytes; helper удалён, original hashes не изменились. Источники: docs/evidence/phase-7-direct-pso/{verification.json,direct-physical-proof.json,pso-kinematics-proof.json,direct-windows.csv,actual-target.json}. Эта функциональная проверка не устанавливает сравнительное преимущество PSO при иной нагрузке или бюджете.

## 4.14. Физический BFO и независимая проверка хемотаксиса

Сессия direct-bfo-7-0e завершилась 21.10.2026 за847s:6attempts/6observations/0failures, без pending trial. Pinned image07b03/source819e, B6/pop2/seed17,40s warmup60s measurement20RPS. Экспорт29.10 сохранил13source files4895434bytes; оригинальные хеши подтверждены.

| Trial | Xms/Xmx MiB | CPU req/lim m | RAM req/lim MiB | p95, ms | J | Keep |
|---|---|---|---|---:|---:|---|
|1|192/448|400/1200|448/896|3.401654|0.338401654|True|
|2|128/576|350/500|704/1280|3.871660|0.418871660|False|
|3|128/320|600/900|768/1280|3.789765|0.543789765|False|
|4|128/576|350/500|704/1280|4.242293|0.419242293|False|
|5|128/320|600/900|768/1280|3.568307|0.543568307|False|
|6|128/320|600/900|768/1280|3.588141|0.543588141|False|

Все окна имеют800warmup+1200measured successes, failed/dropped0,13/13fresh steps/coverage1, restart/kernelOOMdelta0. Пять candidates физически применены и откатились по худшей J; это валидные оценки, не failed trials. Проверка actual desired/status CPU/RAM и JVM heap до/после каждого окна прошла. У trials2/4 и3/5/6 одинаковые дискретные конфигурации, но отдельные свежие окна; всего3unique configurations, без кэширования результатов.

Независимый аудитор scripts/verify_chemotaxis_trace.py не вызывает производственный optimizer/search generator. Реальные global encoded coordinates и independently audited J воспроизводят initial2, chemotaxis2 и второй swim1. Seed1026, step0.0816, maximum raw coordinate error0.0. После trials4/5 улучшилась только частица1, поэтому trial6 оценивает только её. Улучшение trial5 относительно trial3 вызвано новым измерением той же дискретной конфигурации; оно показывает чувствительность выбора active к шуму, а не устойчивое преимущество. Улучшение fitness частицы не означает принятие её конфигурации safety controller относительно baseline.

В этом бюджете не достигнуты reproduction и физическое dispersal. Реализация является объявленным greedy BFO вариантом, сохраняющим текущее fitness, без заявления о каноническом accumulated-health BFO. Отдельная проверка поздних стадий при большем бюджете остаётся обязательной. Три regression tests обнаруживают повреждённые копии initial/tumble/swim координат и feedback, отменяющий улучшение частицы1. Полный unit набор179PASS14.038s; strict auditor0errors.

Перед экспортом29.10 Docker был выключен. Восстановлены существующие3Ready узла без пересоздания кластера и без повторения BFO. Actual-target.json фиксирует уже новые container IDs и restartCount1 после запуска среды; actual API/JVM/kernel ресурсы совпадают с последним durable решением. Это отдельное доказательство текущего состояния, не утверждение о неизменном JVM-процессе с21.10. Источники: docs/evidence/phase-7-direct-bfo/{verification.json,direct-physical-proof.json,chemotaxis-equations-proof.json,direct-windows.csv,actual-target.json}. Результат подтверждает функциональное исполнение раннего BFO, но не сравнительное превосходство при20RPS/B6.

## 4.15. Обслуживание стенда и отказ до начала hybrid-измерений

Перед hybrid-сессией29.10.2026 выполнен maintenance rollout после перезапуска Docker. Deployment UID, образ, ресурсы и вся spec сохранились, кроме kubectl.kubernetes.io/restartedAt в Pod template. Новые JVM/JAR/kernel и restartCount0 проверены preflight. Однако прежний terminal rolled_back intent BFO по-прежнему связывал recovery с исходной spec. Первый hybrid Job UIDb6f11631-0f86-4936-b05f-6f373f398de7 завершился RecoveryRequired до proposal: Deployment spec/UID changed outside rollout intent.

Сохранены исходный error log, terminal Job/Pod и readonly export7files7556bytes. Проверка hash chains показывает только cli_session_started/error, direct_header и trial_header; requests отсутствует. Следовательно, это initialization safety stop, а не измерение J или failed physical trial. Причина — выполненная оператором аннотация restart, а не дефект hybrid feedback. Защитная проверка не ослаблена.

Разработана отдельная явная maintenance-процедура scripts/retire_completed_maintenance_intent.py. Она допускает только доказанное restart-only отличие от сохранённой terminal spec, проверяет terminal writer Jobs/Pods/VPAOff и явно освобождённый Lease, архивирует исходный intent и live Deployment до изменения, захватывает writer Lease через CAS, тестирует UID/resourceVersion/spec/encoded intent и снимает только completed metadata annotation. Spec и все журналы сохраняются. Исходный PREPARED archive и отдельный PASS result сохранены; ресурсы/образ/API/JVM/kernel повторно проверены, политика совпала с исходной конфигурацией сессии. Pending intent или произвольные внешние изменения не могут быть приняты этой процедурой.

Пять regression tests покрывают реальные snapshots, отрицательные копии и отсутствие trial в исходном отказе. Fullunit184PASS10.088s; explicit strict0errors. Исходные typing diagnostics сохранены отдельно. Resume Job UIDb7bc92f8-6969-4634-bf05-96e29c0360e3 использует ту же direct-hybrid-7-0e сессию, configuration и pinned runtime; измерительные результаты на данном этапе ещё не заявлены. Во время функционального запуска выполнялись host unit tests, что дополнительно запрещает трактовать его как изолированное сравнение производительности.
После разбора отказа preflight дополнен verify_completed_intents: terminal state/UID/spec fingerprint проверяются до создания campaign files. Regression на реальных snapshots подтверждает отклонение обнаруженного конфликта и допуск состояния после явного архивирования. Итоговый полный unit-набор185PASS11.455s, шесть целевых checksPASS; strict обоих операторских скриптов0errors. Recovery guard внутри frozen engine не изменён.

## 4.16. Физический direct hybrid и проверяемое продолжение сессии

Resume Job UIDb7bc92f8-6969-4634-bf05-96e29c0360e3 завершился29.10.2026 в08:03:23Z за874s:6attempts/6observations/0failed trials/pendingnull, optimizer exit0/restart0. Сессия direct-hybrid-7-0e и configuration не пересоздавались. Исходная initialization error из§4.15 сохранена, но не выдаётся за физическую попытку с измеренным J. Pinned source819e/image07b03, B6/pop2/seed17,40s warmup60s measurement20RPS неизменны.

| Trial | Xms/Xmx MiB | CPU req/lim m | RAM req/lim MiB | p95, ms | J | Keep |
|---|---|---|---|---:|---:|---|
|1|192/448|400/1200|448/896|3.384071|0.338384071|True|
|2|128/576|350/500|704/1280|3.533647|0.418533647|False|
|3|128/320|600/900|768/1280|4.045038|0.544045038|False|
|4|128/576|350/500|704/1280|3.636513|0.418636513|False|
|5|128/448|500/700|640/1280|3.687374|0.453687374|False|
|6|128/576|350/500|704/1280|3.485164|0.418485164|False|

Все6окон имеют800warmup+1200measured successes:4800+7200успешных HTTP, failed/dropped0,13/13fresh steps/coverage1, kernelOOMdelta0/restarts0. Пять candidates физически применены и откатились по худшему J. Четыре уникальные конфигурации, в том числе свежие повторные измерения trials2/4/6. Actual candidate desired/status resources и JVM heap до/после каждого окна, raw counts/quantiles/kernel/route и конечная safe-конфигурация через API/JVM/cgroups независимо проверены.

Независимый equation audit воспроизвёл initial2, PSO2 с inertia0.7 и chemotaxis1 с step0.0432, seed1026 и max raw coordinate error0.0. Trial6 оценивает только первую строку активной популяции из-за оставшегося бюджета. Он улучшил fitness частицы0 относительно trial4, но повторного swim после этого нет. Reproduction и dispersal не достигнуты. Доказано исполнение обеих численных ветвей на реальных измерениях; полнота поздних стадий и сравнительная эффективность этим запуском не установлены.

Readonly export сохранил13source files4908609bytes. Дополнительный verify_session_continuity.py подтвердил неизменную configuration и byte-exact prefixes трёх журналов относительно initial-failure export: operations1145→1384135bytes/2→90events; model304→9813bytes/1→13events; trials3000→23885bytes/1→31events. Сохранены исходные error events и hash chains. Шесть новых tests проверяют реальный trace, изменённые координаты/feedback и самосогласованные копии с чужим journal header или изменённой configuration. Fullunit191PASS7.856s, strict нового continuity auditor0errors. Source/core engine не изменён; нового полного HTTP regression run не заявляется.

Источники: docs/evidence/phase-7-direct-hybrid/{verification.json,direct-physical-proof.json,chemotaxis-equations-proof.json,continuity-proof.json,direct-windows.csv,actual-target.json}. Во время функционального запуска выполнялись host unit tests. BO-selected baseline, малый budget/arrival rate и различия JVM состояния запрещают интерпретацию этой таблицы как доказательства превосходства hybrid над другими методами.

В docs/research-protocol.md сохранён проект основного протокола: пилот давления/прогрева/дисперсии, равные бюджеты физических попыток, отдельный режим VPA, randomized blocks, JVM/resources/joint абляции, independent validation и CI. Он не является уже замороженной пререгистрацией или результатом сравнения. Предложенный B97/pop4 оставляет оценки после четвёртого reproduction cycle при постоянном контексте; параметры пилота и число повторов ещё должны быть определены. Перед основными кампаниями обязательна масштабируемая замена нынешнего logs-based export64MiBraw/6MiBgzip.

## 4.17. Потоковый экспорт для больших экспериментальных серий

Старый экспорт через base64 в kubectl logs ограничен64MiBraw/6MiBgzip и собирает архив в памяти. Добавлен отдельный export_optimizer_stream.py, сохранивший прежний manifest interface и legacy tool. Standalone sender session_archive_stream.py передаётся в pinned readonly helper через stdin; бинарный stdout exec записывается сразу на диск без текстовой перекодировки. Sender SHA и image/PVC/helper UID сохранены.

Отправитель держит shared nonblocking flock трёх журналов, перечисляет файлы после locks, отвергает symlink/FIFO, читает ограниченными порциями и вычисляет SHA на отправляемых байтах. Receiver проверяет пути/типы/дубликаты/размеры, exact receipt и gzip CRC, распаковывая только в новый staging. Финальная публикация выполняется после успешного exec, проверенного PVC UID и подтверждённого удаления helper с API UID precondition. Default raw limit4GiB/file limit10000/receipt4MiB являются политикой ограничения, а не утверждением о безграничной масштабируемости. Ошибки сохраняют spool/partial без готового output.

| Проверка реальной сессии | Source files | Raw bytes | Gzip bytes | Результат |
|---|---:|---:|---:|---|
| Hybrid, первая streaming версия |13|4908609|552877|Все исходные byte hashes совпали, generic audit PASS|
| BFO, окончательный sender |13|4895434|570343|Все исходные byte hashes совпали, generic audit PASS|

Проверены не только три WAL, но и все13source hashes каждой сессии. Измерения не повторялись и не изменялись. Отдельный transport stress test использовал80MiB entropy bytes и копии startup headers:83893636raw/83917343compressed bytes. Это не набор результатов JVM. При Linux cgroup memory.max134217728bytes sender maxRSS составил24432KiB, peak Python allocations receiver4439718bytes. Tracemalloc не измеряет полный Windows process RSS. Превышены оба прежних лимита, но передача4GiB и полный projected research storage этим тестом не заявляются.

Пять unit tests проверяют actual startup bytes, corrupt receipt/CRC/truncation, traversal/symlink/duplicate/footer order и лимиты. Реальные Linux guards проверены для exclusive flock, symlink, FIFO, missing lock и file count. API fixtures без PVC подтверждают отказ при активном Pod и suspended Job до создания exporter/output; cleanup подтверждён. Первоначальный PodSecurity отказ fixture без seccomp и typing diagnostics сохранены, исправления проверены. Полный unit-набор196PASS7.039s, strict пяти скриптов0errors для Linux/Windows, engine/source819e не менялся. Новый полный HTTP regression run не заявляется.

Источники: docs/evidence/phase-7-stream-equivalence.json, phase-7-stream-large-release-proof.json, phase-7-stream-linux-guards.json, phase-7-stream-writer-guards.json и исходные streaming exports. Таким образом, старый logs cap снят проверенным альтернативным транспортом. Следующий этап — live пилот давления/прогрева/дисперсии, оценка projected storage и фиксация основного сравнительного протокола; исследовательские выводы по-прежнему не подменяются transport tests.

## 4.18. Независимое исходное состояние и запуск пилота давления

До новых нагрузочных результатов зафиксирован exploratory plan docs/pilot-pressure-plan.md. Выбран baseline прежнего tracked functional.json: Xms128/Xmx512MiB, CPU500/1000m, RAM512/1024MiB на Pod; он не выбран по минимуму прежнего BO и не объявляется оптимальным. Controller startup требует actual==durable safe state, поэтому применено явное операторское обслуживание через production RolloutActuator/KubernetesLease и отдельный Journal, без traffic/Measurement/J.

Инициализация фактически завершилась PASS: тот же Deployment UID, две новые JVM/Pod identities, restart/kernelOOM0; applying/applied/accepted подтверждены durable write events. Повторный owned preflight подтвердил desired/status/JVM/JAR/kernel. Старые optimizer histories не изменены. Три actual-record regression tests и полный unit-набор199PASS7.681s, strict initializer0errors выполнены до нагрузки. Изначальная неполная проверка набора Journal events исправлена после изучения rollout_write_confirmed; исходная диагностическая запись сохранена.

Новая static session pressure-pilot-7-1 имеет budget5, seed29,40s warmup60s measurement, MIXED allocation1024KiB/cpu_iterations10000/retain0 и deterministic rates50/100/200/400/800RPS. Planned arrivals62000warmup+93000measured не выдаются за successes. SLO/quality/kernel guards сохранены. Новый контекст может требовать baseline calibration; при BaselineRejected или ином отказе сохраняются реальные raw logs и решение safety, без фиктивного J и без слепого перезапуска.

До начала записаны environment и hashes плана/config. Docker VM имеет12CPU/7966236672bytes RAM;3kind nodes делят эту VM. Host C: свободно39908720640bytes; PV guest df сообщает виртуальное свободное место порядка1TB, что не доказывает такую физическую ёмкость host. PVC request1GiB не заменяет измерение actual available space. После пилота требуется actual bytes/arrival и projected storage для больших серий.

Job UIDc51c796e-23b3-492a-a4fa-894c5e7cc32c создан однократно и подтверждён Running/restart0. Canonical config SHA a74a60e53ecca0a1a59fb64c310ead208b2d1df4c70844bcf4f8095430bd72a9. На данном этапе измерительные результаты пилота ещё не заявляются. Один восходящий sweep не отделяет rate от времени/JIT/GC и не определяет variance между кампаниями; нужны дальнейшие фиксированные повторы/профили/прогрев, после которых основной confirmatory protocol фиксируется отдельно.

## 4.19. Результаты MIXED-пилота и независимый пересчёт метрик

Pressure pilot завершился за533s:5attempts/5observations/0failures/pendingnull, exit0/restart0. Все пять trials являются baseline calibration новых контекстов; конфигурация128/512heap500/1000m512/1024MiB и обе JVM/Pod/container identities оставались неизменны. Подтверждены62000warmup+93000measured successes, failed/dropped/restarts/kernelOOMdelta0 и13/13fresh steps/coverage1 в каждом окне. Экспорт12source files45987564bytes, gzip5913017bytes, выполнен readonly streaming; конечный API/JVM/kernel state проверен.

| RPS | Measured successes | HTTP p95 ms | HTTP p99 ms | CPU cores, сумма | GC p99 ms | Max throttled periods % |
|---:|---:|---:|---:|---:|---:|---:|
|50|3000|3.825026|5.018235|0.142747|4.050999|0.636943|
|100|6000|3.422944|4.003605|0.153132|3.007664|2.512563|
|200|12000|2.278012|3.273218|0.172324|2.090818|3.571429|
|400|24000|2.147398|3.424337|0.264208|2.090959|1.886792|
|800|48000|2.011652|3.073965|0.402270|2.092086|0|

Дополнительно к raw HTTP/count/quantile/kernel/route/replay аудиту разработан независимый arithmetic audit serialized Prometheus responses без вызова production collector. Он повторно проверяет cohort labels, sample time grid/freshness, complete steps, mean суммарного CPU, максимум суммы memory/heap, максимум per-Pod throttle period fraction и p99 из pooled cumulative GC buckets. Все полученные значения совпали с сохранёнными Measurement. GC quantile является histogram estimate, а increase counters могут быть дробными из-за extrapolation; их нельзя выдавать за восстановленные индивидуальные GC events.

Frozen plan/config bytes упакованы в ZIP после завершения, но проверены по hashes seal, записанного до результатов; canonical policy совпала с реально использованной configuration. Это решает newline portability без ретроспективной замены условий. Проверены CLI scales, actual arrival contexts и planned-vs-actual counts. Запросов155000, но независимая серия одна, а не155000повторов алгоритма.

![MIXED pilot: HTTP, CPU, GC и throttling](../artifacts/figures/pressure-pilot/pressure-pilot.png)

Рисунок: один восходящий sweep, по одному окну на rate, без выдуманных CI/smoothing. PNG300dpi/SVG созданы из25точных audited values; подписи/единицы/читаемость/отсутствие clipping визуально проверены. Source CSV/proof hashes сохранены; analysis dependencies и renderer отделены от engine environment. Engine unit checks подтвердили NumPy2.3.5; отдельный Matplotlib3.11.2 analysis environment не меняет pinned Linux runner.

На800RPS средний CPU0.40227cores составляет20.1135% суммарного limit2cores; p95 существенно ниже SLO200ms. Следовательно, средний CPU далёк от quota в исследованном диапазоне. Снижение latency при повышении rate не позволяет установить улучшение от нагрузки: rate и elapsed JVM time/JIT/GC state смешаны. При постоянных requests ресурсный вклад J остаётся0.4, а J=0.4+0.001L95. Изменение J не является экономией ресурсов или успехом нового поиска конфигурации.

Четыре новых regression tests проверяют actual sweep и отрицательные копии Prometheus samples/GC/identity/missing data/frozen configuration. Первоначально тест менял nonpeak memory/heap sample, что могло корректно не менять максимум; проверка исправлена на изменение реального peak. Диагностика сохранена. Полный unit-набор203PASS8.055s; strict обоих независимых аудиторов и отдельного figure builder0errors. Matplotlib style kwargs описаны узким Protocol boundary; строгая проверка численных данных не отключалась. Новый полный core HTTP regression не заявляется: source819e не изменён.

Request logs45247795bytes/155000arrivals дают291.921258bytes/arrival. Проекция для97окон по100s при800RPS —2265308963bytes (~2.11GiB) только requests, без WAL/telemetry/repeats/temporary copies. Это расчёт по пилотному формату, не измеренный B97 dataset. Он превышает PVC request1GiB; фактический hostPath не делает request доказанной физической квотой. До больших серий обязательны storage/archival/retention решения и проверка free space, без удаления единственной копии raw data.

Источники: docs/evidence/phase-7-pressure-pilot/{verification.json,actual-target.json,pressure-proof.json,pressure-pilot.csv}, phase-7-pressure-plan-snapshot.zip и artifacts/figures/pressure-pilot/{provenance.json,requirements.lock}. Следующие bounded pilots должны отдельно усилить CPU work, затем изучить allocation/GC, warmup durations и fixed-rate repeats. Основной confirmatory protocol и сравнительное преимущество ещё не установлены.

## 4.20. Подготовка отдельного CPU-пилота

После слабого среднего CPU давления MIXED выбран отдельный exploratory workload: profileCPU/cpuIterations1000000/allocationKib0/retainKib0. Java service для CPU отключает явную payload allocation и выполняет зависимый xorshift/add loop с возвратом checksum. Source maximum iterations2000000; pinned actual JAR и отсутствие Deployment command/args/envFrom/WORKLOAD/SPRING overrides проверены. Оба Pod дополнительно приняли один записанный API-proxy probe, вернув CPU/allocatedBytes0/cpuIterations1000000/retainedBytes0. Probe latency не является Service performance sample.

Исходная independent JVM/resources configuration128/512/500/1000/512/1024 сохранена без повторной инициализации; JVM warmed после MIXED. Нулевая явная allocation не означает отсутствия любых HTTP/JVM allocations или GC. Actual preflight снова подтвердил kernel/JAR/Ready/restart0/VPAOff/terminal writers; проверен storage headroom.

Frozen plan docs/pilot-cpu-plan.md: staticB5/seed31,25/50/100/200/400RPS,40s warmup60s measured/cooldown5, concurrency32/timeout5. Planned31000warmup+46500measured arrivals не выдаются за реальные successes. SLO и data-quality/kernel guards сохранены; при отказе не разрешается слепое продолжение ради полного графика.

Plan/config/seal ZIP создан до Job. Canonical config SHA9ede4a8298d8fd28eabc4b98b3a115eaa916bd11e7b986a782ecde79f41698b7. Job UID5af81bdd-42fd-48f6-a0d7-cbc80a24d641 создан один раз и подтверждён Running/restart0, pinned source819e/image07b03. Измерительных выводов до terminal raw audit нет.203unit checks программы уже пройдены; новая configuration проверена offline CLI/server dry-run/real probes, во время нагрузки новые builds/tests не запускаются.

Эта серия меняет workload и использует warmed cohort, поэтому не является causal CPU-vs-MIXED comparison, холодным стартом или независимыми repeats. Следующие решения по pressure range принимаются после actual audit, до freeze основного confirmatory protocol. Большие бюджеты и хранение данных остаются отдельной обязательной частью исследования.

## 4.21. CPU1M: результаты, workload attribution и нулевые GC counters

CPU pilot UID5af81bdd-42fd-48f6-a0d7-cbc80a24d641 завершился за533s:5attempts/5observations/0failed trials/pendingnull, exit0/restart0. Подтверждены31000warmup+46500measured successes, failed/dropped/restarts/kernelOOMdelta0,13/13fresh steps/coverage1 в каждом окне. Все trials являются baseline calibration новых контекстов: конфигурация128/512/500/1000/512/1024 и обе JVM/Pod/container identities неизменны. Финальный API/JVM/kernel state отдельно проверен.

| RPS | Measured successes | HTTP p95 ms | HTTP p99 ms | CPU cores, сумма | GC p99 ms | Max throttle |
|---:|---:|---:|---:|---:|---|---:|
|25|1500|4.932017|5.240115|0.064684|Не оценивался: GC increase0|0|
|50|3000|4.695499|5.108948|0.122661|2.093656|0|
|100|6000|4.029852|4.333657|0.229443|2.093656|0|
|200|12000|3.928694|4.251474|0.443738|2.093656|0|
|400|24000|3.694545|3.922874|0.796680|2.091908|0|

Streaming export сохранил12source files23565197bytes/gzip2990279bytes. Generic hash-chain/model/ledger/raw-count/quantile/kernel/route audit PASS. Дополнительная CPU ветка аудитора проверяет собственный sealed ZIP, CLI scales, actual contexts и raw workload headers: profileCPU,1000000iterations,allocation0/retain0 и RunnerOptions должны совпасть с frozen configuration. Прежняя MIXED ветка сохранила свои строгие проверки. Независимая Prometheus arithmetic также прошла.

В первом measured окне оба gc_count vector доступны и дают0increase; buckets закономерно не запрашивались. Measurement convention gc_pause_p99_ms=0 в этом случае не означает, что реальные GC паузы имели нулевую длительность: percentile пустого распределения не оценивается. Поэтому отдельный CPU figure не рисует GC p99 точку при25RPS. При отсутствии gc_count audit отказывает, а не подставляет0. В остальных окнах increase положителен и может быть дробным из-за Prometheus extrapolation; малое число событий/bucket resolution ограничивают интерпретацию p99.

![CPU1M pilot: HTTP, CPU, GC и throttling](../artifacts/figures/cpu-pilot/cpu-pilot.png)

График300dpiPNG/SVG проверен визуально: подписи/единицы/шкалы читаемы, clipping нет, zero-event GC point отсутствует, confidence intervals не выдуманы. Source CSV/proof hashes и renderer provenance сохранены; numerical JSON не содержит NaN. Аналитическое окружение по-прежнему отделено от engine runtime.

При400RPS CPUmean0.79667986cores=39.83399% суммарного limit2cores. Throttle fraction0 относится к сохранённым свежим grid samples. Исследованный диапазон не показывает насыщения среднего CPU. Снижение latency при росте rate не доказывает causal effect: rate и elapsed JVM time/warmed state смешаны. Это не paired сравнение CPU и MIXED: workloads/rates/seeds различаются. Ресурсная часть J остаётся0.4.

Четыре новых actual-record tests покрывают frozen CPU workload/counts, confirmedzeroGC-vs-missingcounter, повреждённый raw header и чужой MIXED plan. С прежними MIXED regression cases8PASS0.297s; полный unit-набор207PASS8.773s. Strict расширенного аудитора и обоих renderer0errors; source819e не менялся, новый полный core HTTP regression не заявляется.

Request logs22850109bytes/77500arrivals=294.840116bytes/arrival. Экстраполяция формата для гипотетического B97@800RPS/100s даёт~2.29GB только requests; это не измеренный CPU@800 dataset и не latency prediction. Capacity/archival/retention остаются необходимыми до основной серии.

Следующая bounded calibration должна заранее зафиксировать CPU2000000iterations в пределах source maximum и rates200/400/800RPS, сохранив guards. При неуспешной последней calibration нужны actual attempt count, successful prefix, partial raw data и причина safety stop; текущий successful-sweep audit нельзя ослабить ради PASS. После определения pressure knee ещё нужны allocation/GC, warmup и независимые fixed-rate repeats перед confirmatory protocol freeze.


## 4.22 Подготовка CPU2M калибровки

До создания отдельного Job зафиксированы200/400/800RPS при2000000CPU iterations, allocation0/retain0, staticB3seed37 и40s прогрева/60s измерения. Обе JVM приняли параметры в отдельных API-proxy probes, не включённых в Service dataset. Исходные ресурсы и warmed cohort сохранены. Canonical configuration SHA42679400a3e1d2717a1dbc1fc6a92a4093207b3d791bfb62776faec300205360; frozen plan/config/manifest/seal находятся в docs/evidence/phase-7-cpu2-plan-snapshot.zip.

План предусматривает остановку при первой непринятой калибровке. Пригодное окно с нарушением SLO остаётся model observation; отсутствие/непригодность данных и safety revocation учитываются отдельно как failures. Независимый классификатор не вычисляет фиктивный J. Четыре новых tests и полный suite211tests PASS проверены до нагрузки. Это подготовка; новые performance results в данном разделе пока отсутствуют. Дальнейшие контролируемые сравнения, повторы и статистика остаются обязательными.


## 4.23 CPU2M: наблюдаемая потеря completion

Реальный Job e785a125-4502-4a77-a2de-cf5df59fdf39 завершился2026-10-29T10:47:19Z с Failed/BaselineRejected; контейнер exit3/restarts0. Серия выполнила три calibration attempts, три observations, ноль model failed_trials. Первые два окна приняты, третье отклонено только по completion_slo. Это предусмотренная остановка по ограничениям, а не успешное завершение Job.

| RPS | Success / scheduled, measure | p95 / p99 ms | CPU cores | Max throttled periods | Исход |
|---:|---:|---:|---:|---:|---|
|200|12000/12000|5.622 / 5.988|0.751672|0%|accepted|
|400|24000/24000|34.102 / 59.661|1.500312|64.26%|accepted|
|800|31931/48000|92.962 / 101.672|1.927553|100%|slo_rejected|


На800RPS начаты и успешно завершены31931/48000запросов, dropped16069, completion66.5229% при SLO99%. Error среди начатых0; p9592.962ms ниже200ms, но dropped не входят в HTTP percentile. CPUmean1.927553cores=96.3777%limit2, max throttled-period fraction1. При400RPS mean1.500312cores и max throttle0.642586 уже показывают локальные ограничения; это не доля времени без CPU.

Coverage1, kernelOOM/restarts0, actual resources и warmed2JVMcohort постоянны. Generic raw/replay audit, independent frozen-prefix/SLO/Prometheus audit и final API/JVM/kernel proof PASS; данные docs/evidence/phase-7-cpu2-pilot. Сохранены все3observations, включая SLO-rejected окно; failed_trials0 не означает успешный Job. Raw10files41046695bytes экспортированы без изменения. CSV и научные PNG/SVG с completion отдельно от latency проверены; независимые repeats/CI отсутствуют.

Observed goodput532.183requests/s на800RPS относится к этому генератору concurrency32 и Service route, не универсальной производительности JVM. Ascending rate смешан с elapsed time/JIT; равномерность HTTP traffic между Pod не доказана. Нарушение completion локализовано между проверенными400 и800RPS только для данных условий. Точный threshold и превосходство алгоритма не установлены. Следуют allocation/GC calibration, fixed-rate repeats/variance и контролируемые comparisons.


## 4.24 Начальная allocation calibration


Sessionallocation-7-1, Job UID1ff4d9f7-8988-4166-9af7-c58fb46a8198 Complete2026-10-30T09:09:49Z. StaticB1/ALLOCATION1MiB200RPS40warm60measure,8000warmup+12000measured successes; measuredfailed/dropped0, coverage1, kernelOOM/restarts0. Результатaccepted/1observation/0model failures, unchanged128/512heap500/1000m512/1024MiB/cohort. Средний CPU0.249228763cores, HTTPp952.417263ms/p993.618519ms; GC histogram estimatep993.035276ms; memory521.730469MiB/heap149.307739MiB, maxthrottledfraction0.03669725. Это не доля потерянного walltime и не независимый repeat.

Genericraw/hash/replay/kernel/route audit с pinned runtime, actualfinalstate и новый allocation-specific auditPASS.8sourcefiles6174684bytes/gzip757040 сохранены readonly streaming export; helper удалён поUID. Regression на настоящем allocationtrace добавлен: targeted7PASS0.086s. Полный suite доJob221PASS9.675s; после добавления нового regression полный suite не повторялся. Запросы API probes не входят в dataset.

Evidence `docs/evidence/phase-7-allocation-1/allocation-proof.json`. Номинальные200MiB/s задают payload request intensity; фактический allocator throughput отдельным counter здесь не проверен. Один GC percentile не описывает всю latency GC и не доказывает устойчивость на16MiB. Следующийразмер4MiB допускается только после fresh actual readiness/terminalwriter/VPAOff/space gate; сохраняется тотжеJVMcohort и first-rejection stop. Ни allocation-7-2, ни7-3 ещё не запущены.


## 4.25 Allocation4MiB и проверка порядка сессий


Sessionallocation-7-2,Job UID62f6b81b-b3b2-492a-8aec-2075025dbfb3 Complete2026-10-30T09:14:37Z. При200RPS и4MiB/request выполнены8000warmup+12000measured successes, failed/dropped0; coverage1, kernelOOM/restarts0.1observation/0model failures/acceptedTrue. HTTPp953.306632ms/p994.160330ms,CPUmean0.258321557cores,GC histogram estimatep992.094875ms,memory peak533.636719MiB,heap peak143.788467MiB,max throttled fraction0.03351955.

Independent raw/hash-chain/replay/route/kernel audit с pinned runtime, finalactualstate и allocation-specific frozenheader/context/outcome/Prometheus auditPASS. Рекурсивно подтверждены accepted predecessor7-1, одинаковые Pod/container/JVM identities и terminal predecessor до creation7-2.8sourcefiles6176356bytes/gzip764051 сохранены, helper удалён поUID. Regression на настоящем secondtrace/predecessor добавлен: targeted8PASS0.131s. Evidence docs/evidence/phase-7-allocation-2/allocation-proof.json.

> [!theory]
> GCp99 во втором окне ниже первого при большем payload. Из двух восходящих warmed окон нельзя вывести улучшение или обратную зависимость. Counts, bucket resolution, GC phases, JIT/time carry-over и случайная вариативность смешаны; p99 histogram estimator не точная длительность каждой паузы. Номинальные800MiB/s не отдельное измерение allocator throughput. Следующая ступень16MiB требует fresh gates и техжеJVM,first rejection stop сохраняется.


## 4.26 Полная allocation calibration и частота GC

Третья sessionallocation-7-3/JobUID1a6004a6-fecd-45b7-a0a6-5ae79ba12016 завершиласьComplete2026-10-30T09:19:06Z, принята. Все3sessions завершилисьaccepted: каждая8000warm+12000measured successes, failed/dropped0,coverage1,kernelOOM/restarts0, unchanged JVM cohort и исходные ресурсы. Всего24000warm+36000measured successes. Все наблюденияbaseline, поиск настроек не выполнялся.

| Allocation MiB | p95 ms | CPU cores | GC p99 ms | GC counter increase estimate |
|---:|---:|---:|---:|---:|
|1|2.417263|0.249229|3.035276|172.374526|
|4|3.306632|0.258322|2.094875|682.921508|
|16|5.766194|0.606046|2.856869|1480.390553|

> [!theory]
> GC p99 описывает распределение длительности отдельных пауз, а не количество сборок и не суммарное время, потраченное на GC. Поэтому рост counter increase172→683→1480 при немонотонном p993.035→2.095→2.857ms не противоречив. Нельзя объявить4MiB более выгодным по одному меньшему percentile. Counter increase рассчитан Prometheus с extrapolation: дробные значения не являются восстановленным целым числом events. GC overhead не вычислялся и не равенp99×count.

> [!code]
> Независимый audit_prometheus_window проверил доступность двух gc_count vectors, labels/timestamps и compatible per-Pod cumulative histogram boundaries, соответствие +Inf buckets counters, pooled histogram interpolation и Measurement. Новый allocation auditor сверил policy/header/context, immutable resource/JVM cohort, CLI/Job terminal и recursive accepted predecessors с chronology. Raw counts/quantiles/hash/replay/kernel/route и actualfinalstate отдельноPASS. Поэтому таблица опирается на сохранённые окна, а не номинальную allocation intensity.

Третье окно сохранено8sourcefiles6170179bytes/gzip761568; helper удалён поUID. Observer82206 завершён0. Regression третьегоокна проверяет всюrecursivechain; полныйsuite224PASS9.358s. Engine/source819e и Linuximage07b03 не менялись. SummaryJSON содержит hashes входных proof/operations; данные docs/evidence/phase-7-allocation-1/2/3.

> [!exam]
> Можно ли назвать это тремя независимыми повторами? Нет. Allocation различается, порядок возрастающий, warmed JVM общая. Rate постоянен, но elapsed time/JIT/GC history смешаны с размером. Нужны отдельные фиксированные условия, повторные кампании и заранее заданная инициализация.

Номинальная payload intensity200/800/3200MiB/s не проверенный allocator throughput; request/protocol/JVM overhead и retainedlastblock не обнуляются. Ни один профиль не удерживает большие payload arrays; блоки64KiB не тест humongous16MiB arrays. Ни ресурсная экономия, ни превосходство оптимизатора не доказаны.

Далее: сохранить научные CSV/графики с provenance и визуальнойQA; провести fixed-rate repeats/variance/warmup и заморозить подтверждающий протокол equalbudgets/seeds/initialization. Main comparisons, абляции, drift, validation/CI, XLSX и полный диплом/защита остаются обязательны. Новую лестницу подгонки нагрузки без научной причины не начинать.


## 4.27 Проверяемая табличная публикация allocation данных

XLSX outputs/allocation-analysis/allocation-calibration.xlsx содержит3original measurement rows и24formula references для вывода payloadMiB,latency/CPU/GC и расчётов completion/goodput/CPUutil. Связь подтверждена perturbation/restoration inputs; сохранённые actuals сверены. CSV повторно прочитан4x12,source/outputSHA и qa.json доступны рядом. Оба листа визуально проверены, OOXML24formulas/noerrorcells. Пересчёт проверенartifact-tool, nativeExcel не запускался. Это публикация трёх калибровок, не независимые повторы или подтверждающее сравнение. ScientificPNG/SVG остаются следующим этапом.


## 4.28 Графическое представление allocation calibration

![HTTP,CPU,GCcounter иGCp99](../artifacts/figures/allocation-pilot/allocation-pilot.png)

Рисунок построен из3independentlyaudited окон;18численныхточек и12CSVколонок наокно связаны сraw Prometheus/proof,6inputSHAпроверены. PNG300dpi иSVG сprovenance/dependencylock доступны artifacts/figures/allocation-pilot. Четыреновыхnegative/actualtestsPASS, fullunit228PASS9.382s,strict0errors иvisualQAPASS. Линиисоединяютточки; CI/сглаживание не добавлялись. Восходящийpayload смешан со временемwarmedJVM, независимыеповторыотсутствуют. НаблюдаемоеGCcountувеличение не следует смешивать снемонотоннымGCp99 илиGCoverhead.


## 4.29 Проект проверки прогрева и межзапусковой вариативности

До новыхданных определён docs/warmup-repeat-protocol.md:5blocks×2fixedworkloads×3warmup10/40/80s,30freshdeploymentruns. WorkloadsCPU2M400RPS иALLOCATION16MiB200RPS,60smeasurement, неизменныйbaseline; порядокseed79031 сериализован, trafficseedpairedвнутриworkload/block. HTTPrequests/Pods неstatisticalrepeats. Sourcepatterns: [NISTblockeddesign](https://www.itl.nist.gov/div898/handbook/pri/section3/pri332.htm), [NISTmeanCI](https://www.itl.nist.gov/div898/handbook/eda/section3/eda352.htm), [Barrettetal2017warmup](https://soft-dev.org/pubs/html/barrett_bolz-tereick_killick_mount_tratt__virtual_machine_warmup_blows_hot_and_cold_v6/). Выбор30runs/5%tolerance — проектноеexploratoryрешение, неготовыйpoweranalysis. ValidSLOrejectedrunsсохраняются, safety/qualityerrorsостанавливаюткампанию, missingmetricsнеподставляются. Executiondriver/configs/sealещётребуютсядоJob. Этотразделописываетплан, не результаты.


## 4.30 Коррекция плана до измерений и подготовка исполняемых политик

Указанный в4.29исходныйплан10/40/80s отменёнДОзапусков: strict RunConfiguration потребовалwarmup>=rate_window30s+step5s. Guardнеослаблялся. Revision2использует40/80/160s,pairedreference160s;30runs/1380000plannedarrivals. Protocol/schedule-v1архивированы, новыхperformanceданныхещёнет. Подготовлены30validatedpolicies/30immutableJobmanifests,62bytehashes+canonicalhashes в63entryZIP. Serverdryrun60objectsPASS; нетреальносозданныхJobs. Исполнительinitialization/lag/UIDresume иfinalsealещётребуются. ОшибкаfirsttestsиfinalPASSсохранены; это проверкаисполняемости, не результатисследованияпрогрева.


## 4.31 Первый фактический опыт протокола повторов

Первыйslotревизии2:ALLOCATION16MiB200RPS,160sпрогрева/60sизмерения,новая2JVMcohortчерезproductionинициализацию128→192→128. JobUID3963ef8d-3319-4da2-b164-b6aeca6eaffdзавершилсяComplete,executorсамвыполнилexport/rawreplay/runtime/actualtarget/initlag/outcomeаудиты,hostWALслотзакрытsafe_to_continue. Lag6.726583sсоответствует0..60s.

Вmeasuredокневсе12000arrivalsуспешны,failed/dropped0;coverage1,OOM/restarts0. p955.527813ms,p996.104448ms,CPUmean0.567397cores,GCp992.830377ms. Прогрев:32000scheduled,31809successes,191dropped —онисохраненыи невыдаютсязауспешные.8rawfiles13107525bytes/gzip1679516,sourceproofdocs/evidence/phase-7-warmup-v2/01/audit.json.

На момент первого checkpoint это был один run одного treatment. К настоящему времени завершены все 30 слотов; анализ приведён в разделе 4.32. Нельзя переносить измерительный completion 100% на весь прогрев или выводить причинный эффект 160s из сравнения с другой cohort. Первичная проверка full unit: 256 PASS / 12.340s, включая regression actual metadata/lag/WAL.

## 4.32 Полная серия прогрева: вариативность и непройденный критерий выбора

По замороженному протоколу revision 2 выполнены 30 из 30 запланированных запусков: пять временных блоков, две нагрузки, три длительности прогрева 40/80/160 секунд. Для каждого запуска создана новая пара JVM; независимая проверка коллекции подтвердила 60 различных Pod UID, 30 Job UID, хеши исходных данных, последовательность журнала и границы initialization lag. Экспортированные исходные файлы занимают 412212147 байт, архивы экспорта — 52412765 байт. Это фактические размеры, а не предварительная оценка.

Измерительные данные пригодны во всех 30 запусках. В 26 окнах выполнены SLO; четыре остальных сохранены и включены в статистику: CPU/40 в блоках 2 и 3 нарушил completion; ALLOCATION/80 в блоке 4 — error и completion; ALLOCATION/40 в блоке 4 — latency, error и completion. Исключение этих окон создало бы смещение отбора.

| Нагрузка | Прогрев, с | Среднее run-level p95, мс | Выборочное SD, мс | CV, % | SLO pass | Медиана разницы половин, % |
|---|---:|---:|---:|---:|---:|---:|
|CPU|40|73.128|20.489|28.02|3/5|125.36|
|CPU|80|30.922|11.252|36.39|5/5|43.97|
|CPU|160|25.611|8.401|32.80|5/5|23.61|
|ALLOCATION|40|74.465|118.921|159.70|4/5|11.06|
|ALLOCATION|80|42.594|81.713|191.84|4/5|6.74|
|ALLOCATION|160|6.022|0.303|5.03|5/5|1.92|

На treatment приходится пять deployment-level повторов. SD рассчитано с ddof=1; среднее пяти p95 не является p95 объединённого потока HTTP-запросов. Большая вариативность ALLOCATION/40 и /80 включает наблюдавшиеся неблагоприятные окна, которые не заменялись повторными успешными запусками.

Для пар по блоку рассчитаны геометрические отношения p95 к опорным 160 секундам и разведочные 95% t-интервалы на логарифмической шкале (n=5, df=4): CPU/40 — 2.902 [1.450; 5.806], CPU/80 — 1.205 [0.762; 1.905], ALLOCATION/40 — 3.845 [0.458; 32.307], ALLOCATION/80 — 1.999 [0.298; 13.427]. Интервалы предполагают независимость временных блоков и приблизительную нормальность log differences; пять наблюдений не позволяют надёжно проверить эти предположения. Интервалы не доказывают эквивалентность и не оценивают преимущество алгоритмов оптимизации.

Первые и последние 30 секунд каждого измерительного окна разделены по scheduled timestamp запроса. В percentile включены задержки всех начатых запросов, в том числе ошибочных; dropped arrivals учитываются отдельно. Абсолютная относительная разница половин определена как $|p95_{first}/p95_{last}-1|$. По заранее зафиксированному правилу медиана этой величины должна быть не более 5% для опорных 160 секунд на обеих нагрузках. CPU дал 23.61%, ALLOCATION — 1.92%. Поэтому результат выбора — **длительность прогрева не выбрана**. Порог после наблюдения результатов не менялся.

На CPU/160 задержка между половинами менялась в обе стороны, что не устанавливает монотонный эффект JIT-прогрева. Серия не позволяет разделить влияние компиляции, приложения, генератора и фоновых помех общей Docker VM. Перед новыми измерениями необходимы диагностика и отдельный протокол; данный результат не обосновывает автоматический переход к основному сравнению алгоритмов.

Протокол заранее задал порог 5%, но не уточнил знаменатель относительной разницы половин. После сбора данных дополнительно проверена конвенция со знаменателем первой половины: $|p95_{last}/p95_{first}-1|$. Обе конвенции приводят к отказу опорного CPU gate; итоговый отказ выбора устойчив к этой неоднозначности. Альтернативный расчёт сохранён и обозначен как postcollection sensitivity check, а не как заранее зарегистрированный анализ.

Воспроизводимость: `python -m analysis.warmup_statistics`; исходный код находится вне замороженного набора исполнителя. Все 30 значений, парные отношения, половины окон и входные SHA-256 сохранены в `outputs/warmup-analysis/statistics.json`; таблица запусков — `runs.csv`, читаемый отчёт — `report.md`. Проверка целостности: `docs/evidence/phase-7-warmup-collection-integrity.json`.

## 4.33 Описательная диагностика опорных окон

После отказа критерия выбора прогрева выполнен post-hoc анализ всех десяти запусков с прогревом 160 секунд. Исходные запросы разделены на 220 интервалов по 10 секунд на стадиях прогрева и измерения. Это зависимые части десяти deployment-level запусков; они не увеличивают число независимых повторов исследования.

В CPU измерительных окнах все запланированные запросы успешны. Однако p95 отдельных 10-секундных интервалов меняется от 5.53 до 54.87 мс, тогда как p95 scheduler lag находится в диапазоне 1.098–1.135 мс. Изменчивость сохраняется в client elapsed — времени от фактического запуска до завершения клиентского HTTP-запроса. Эта компонента включает сетевое взаимодействие, очереди и серверную обработку; она не является чистым временем выполнения Java-метода. Quantiles компонент задержки неаддитивны.

По исходной сетке Prometheus (13 точек, шаг 5 секунд, overlapping rate window 30 секунд) суммарный CPU двух Pod меняется от 1.297 до 1.634 cores. Максимальная доля throttled periods по Pod достигает 0.6409. Этот показатель не является долей потерянного wall time. Семантика квоты и периодов дана в [Linux CFS bandwidth control](https://docs.kernel.org/scheduler/sched-bwc.html), интерфейс cgroup v2 — в [документации ядра](https://docs.kernel.org/admin-guide/cgroup-v2.html#cpu). Среднее потребление ниже суммарного лимита не исключает ограничение внутри отдельных периодов.

Диагностика показывает изменчивость задержки после запуска клиентского запроса и наличие throttling, но не идентифицирует причинный механизм. В сохранённых отчётах отсутствуют временные ряды JIT и отдельных GC pauses. Поэтому нельзя приписать колебания исключительно компиляции или CFS, а также считать произвольное увеличение прогрева доказанным решением. Новое контролируемое исследование должно заранее определить необходимые наблюдения и вмешательства. Результат выбора прогрева из раздела 4.32 не изменяется.

Воспроизводимость: `python -m analysis.warmup_diagnostics`; входные SHA-256, исходные запросы Prometheus, 220 HTTP bins и 130 metric points сохранены в `outputs/warmup-diagnostics/diagnostics.json`. Программа сверяет счётчики и полные p95 каждой фазы с исходными summaries; timestamps используются для назначения запроса в интервал по плановому началу.

## 4.34 Дополнительная историческая телеметрия компиляции и GC

После исходного анализа отдельно извлечены исторические counters из центрального Prometheus для всех десяти опорных запусков. Это post-hoc evidence с самостоятельным provenance, а не часть заранее замороженного CollectionReport. Независимый аудит 60 ответов подтвердил исходные Pod UID/JVM run ID, соответствие treatment schedule, контрольные суммы, сетку 5 с, постоянство process start time и монотонность счётчиков. Максимальный source age составил 4.761 с. Старые outcomes и критерий выбора прогрева не изменялись.

Scrape time восстановлен из evaluation time и отдельно сохранённого age. Для каждого запрошенного интервала использованы только первые и последние доступные scrapes строго внутри его границ. Внутри 60-секундного измерительного окна охвачено приблизительно 55 с на каждой JVM. Пропуски ранних GC series не заменялись нулями, приросты не экстраполировались на полные окна.

| Нагрузка | Compilation Δ, мс | GC count Δ | GC sum Δ, мс |
|---|---:|---:|---:|
|CPU|600–990|8–10|47–66|
|ALLOCATION|559–904|777–983|1500–1873|

Таблица содержит наблюдаемые диапазоны пяти запусков на нагрузку; каждый прирост суммирован по двум JVM на их собственных внутренних spans. Диапазоны не являются доверительными интервалами. Compilation counter продолжает расти на обеих нагрузках. Согласно [Java 21 CompilationMXBean](https://docs.oracle.com/en/java/javase/21/docs/api/java.management/java/lang/management/CompilationMXBean.html), показатель приблизительно суммирует elapsed time compiler threads; его нельзя интерпретировать как CPU usage или процент замедления.

![HTTP p95, compilation counter и throttling в опорных окнах](../artifacts/figures/warmup-reference-diagnostics/reference-diagnostics.png)

График сохраняет исходные deployment-level curves и разные временные основания метрик: HTTP bins по scheduled timestamps, compiler counter по удержанным source scrapes, throttle как overlapping 30s rate на сетке 5 с. Конечные приросты compiler curves сверены с независимым аудитом. Наличие роста compilation counter и GC activity не устанавливает причинное влияние на скачки HTTP p95. Измерения остаются зависимыми внутри одного запуска; решение о недостаточности оснований для выбора прогрева сохраняется.

Воспроизводимость: `python -m analysis.audit_historical_telemetry`, затем `python -m analysis.plot_reference_diagnostics` с изолированными plotting dependencies. Все raw responses сохранены в `docs/evidence/phase-7-historical-telemetry`; numerical audit и индивидуальные scrape boundaries — в `outputs/historical-telemetry-audit/audit.json`. Семантика lookback описана в [Prometheus Querying basics](https://prometheus.io/docs/prometheus/latest/querying/basics/#staleness).

## 4.35 Подготовленный факторный follow-up: результаты пока отсутствуют

Read-only inventory текущей среды подтвердил availableProcessors=1 и quota100000/100000 на обоих target контейнерах при CPU limit1000m, без явного ActiveProcessorCount. Это существующая cohort после рестарта среды; она не является новым performance trial. Проверены три Ready nodes, отсутствие активных optimizer Jobs и VPA Off.

До новых данных разработан отдельный finite protocol: пять блоков, warmup160/640s × CPU limit1000/2000m,20freshdeployment runs. CPU2M400RPS, measurement120s, heap/memory/request/G1 и SLO сохраняются. Planned arrivals4160000; длительность traffic windows10400s. Изменение CPU limit трактуется как комплексное вмешательство, включающее возможное изменение JVM ergonomics, а не как чистый CFS effect. Новые120s окна не объединяются со старыми60s повторами.

Подготовлены20policies и20manifests в44-entry ZIP с source SHA; production parser и шесть tests PASS, strict0errors, server dry-run40objects PASS. Ни одного follow-up Job не создано. Bundle имеет статус PREPARED_NOT_EXECUTION_READY: до исполнения нужны20-slot executor, variable-limit initialization audit, storage/archive gate и source/runtime seal. Старая30-slot/1000m state machine не должна применяться к новому плану путём обхода проверок.

Протокол: `docs/cpu-followup-protocol.md`; подготовка: `analysis/prepare_cpu_followup.py`; archive `docs/evidence/phase-7-cpu-followup-prepared.zip`. Четыре парных контраста и обработка failed/missing заранее определены в протоколе. Этот раздел описывает подготовку; performance outcomes и выводы о факторах отсутствуют. Предыдущий отказ выбора warmup остаётся действительным.

## 4.36 Предварительная проверка телеметрии и сохранности данных

До исполнения новой серии проверен отдельный prospective capture path для compilation/GC/process-start/thread metrics и source ages. Read-only запросы к двум текущим простаивающим JVM сохранили6настоящих ответов Prometheus; максимальный source age составил4.340000152587891s. Они явно помечены как проверка транспорта без workload и study ordinal. Новая нагрузка не создавалась, warmup/measurement events не подставлялись. На10ранее сохранённых reference runs новый auditor воспроизвёл прежние observed increments; в synthetic120s cases дополнительно проверены60s halves и сохранение полностью отсутствующих GC series как unknown/null.

Проверка local compression/rehydration старой terminal CPU-сессии включила11files/26073194raw bytes. Получен архив3332118bytes; CRC/footer и SHA каждого восстановленного файла совпали с исходным, исходная копия сохранена. Артефакты: `docs/evidence/phase-7-study-storage-roundtrip.json` и `.tar.gz`.

Free-space snapshot перед новой серией дал27509526528B host free при расчётной потребности20835615744B; PV filesystem reported1002963656704B free. Budget учитывает suffix arrivals, rate>=300B/arrival,32MiB metadata/run,6copies,25%margin и отдельный резерв6GiB. Это явная инженерная projection и текущая проверка доступности, а не гарантия будущих размеров/ёмкости. Requested PVC1GiB не объявляется физической quota. Новые checks ещё должны быть включены в source/runtime-sealed driver до первого follow-up Job; сравнительные performance outcomes пока отсутствуют.

## 4.37 Первый фактический follow-up run

После code checkpointbe6312e создан actual pre-data seal с117source/input hashes. Slot1/block1: CPU2000m на каждом Pod, warmup160s, measurement120s, CPU2M400RPS/staticB1/seed3001. Job UID9f9db509-5223-4fb8-956c-e812015ba80d Complete/exit0. Fresh192→128 initialization, journals/config/kernel/identity checks PASS; обе JVM фактически показывают availableProcessors2 против1 в исходной1000m cohort. Инициализация до actual warmup заняла8.5945s.

Warmup64000/64000 и measurement48000/48000успешных arrivals,failed/dropped0. В measurement p955.41219ms,p995.76118ms,CPUmean1.49709cores(sum2Pod),max throttled-period fraction0,coverage1,OOM/restarts0. Supplementary capture до slot_audited сохранил6responses,max source age4.944s; observed compilation delta1158ms,GC count20,GC sum56ms(sum2JVM) на spans около115s/JVM, без экстраполяции на120s границы.

Archive roundtrip11files/33111777raw bytes/4264643gzip bytes прошёл CRC/footer/SHA проверки с сохранением source. Whole proof связывает primary, supplementary и archival gates; host process58755 завершился0/SLOT_AUDITED. Триactual-trace regression tests PASS0.315s после завершения Job. Источники: `docs/evidence/phase-7-cpu-followup/01` и actual execution seal. Это один deployment-level run; остаются19planned repeats и анализ. Преимущество optimizer или выбранный universal warmup этим результатом не устанавливаются.

## 4.38 Второй прогон и граница возобновления

Во втором слоте первого блока на каждом Pod был установлен лимит 1000m. После 640 с прогрева за 120 с измерения завершились все 48 000 запланированных запросов. Ошибок, пропусков, OOM и перезапусков в измерительном окне не зафиксировано. p95 составил 34,16 мс, p99 — 51,10 мс, среднее суммарное потребление CPU — 1,461 ядра. Проверены первичные данные, дополнительная телеметрия и восстановление архива. Источник: `docs/evidence/phase-7-cpu-followup/02/audit.json`.

После паузы контейнеры и процессы JVM были перезапущены, а контрольная сумма установленных Python-зависимостей Windows-хоста изменилась при прежних версиях. Образы измерительного Job, 117 файлов исходного seal, расписание и первые 21 запись WAL сверены. До нового измерения отдельный seal продолжения связал новый отпечаток хоста, наблюдавшуюся maintenance-когорту и исходные доказательства. Эта когорта служит исходным состоянием для двух штатных роллаутов, после которых допускаются свежие JVM.

Граница проходит внутри первого блока. Результаты всех фактически выполненных слотов сохраняются. При обработке парных контрастов основной результат по полным блокам должен сопровождаться анализом чувствительности без первого блока. Сравнение двух отдельных прогонов одновременно смешивает длительность прогрева и CPU limit, поэтому не позволяет оценить эффекты факторов по отдельности.

## 4.39 Третий прогон после возобновления

В третьем слоте первого блока обе JVM получили 2000m CPU и сообщили `availableProcessors=2`. После штатной подготовки запущен Job с UID `d4bffd92-b7ee-4182-8c57-d187668136cd`, который завершился с условием Complete. Между окончанием подготовки и началом прогрева прошло 8,54 с. За 640 с прогрева из 256 000 запланированных запросов 255 875 завершились успешно, 125 не стартовали, ошибок среди запущенных запросов не было.

За следующие 120 с завершились все 48 000 запланированных запросов. Ошибок, пропусков, OOM и перезапусков не зафиксировано. p95 составил 5,397 мс, p99 — 5,754 мс. Среднее потребление CPU составило 1,466 ядра по двум Pod, максимальная доля ограниченных CFS-периодов — 0,00498. Дополнительная телеметрия показала прирост compilation time 549 мс и 18 пауз GC суммарной длительностью 23 мс по двум JVM на интервалах около 115 с. Эти значения относятся к интервалам между фактическими scrape.

Архив проверен побайтно после восстановления: 89 234 610 байт исходных данных и 11 131 830 байт сжатого архива. Аудит слота записан под номером 31 в WAL. Путь к доказательствам — `docs/evidence/phase-7-cpu-followup/03`. Прогон сохраняется с отметкой о переходе между средами. Оценка эффектов отложена до завершения блоков.

## 4.40 Завершение первого блока

Четвёртый слот проведён с лимитом 1000m на Pod и прогревом 160 с. Обе JVM сообщили `availableProcessors=1`. После завершения инициализации прошло 7,85 с до начала прогрева. Из 64 000 запланированных запросов прогрева 62 561 завершились успешно, 1 437 не стартовали и 2 завершились ошибкой. В измерительном окне завершились все 48 000 запросов без ошибок, пропусков, OOM и перезапусков. p95 составил 21,979 мс, p99 — 41,573 мс, среднее суммарное потребление CPU — 1,462 ядра. Проверены первичные данные, дополнительная телеметрия и архив. Job `e062c751-f41d-4881-a6cc-89f00047dc56` завершился с условием Complete. Источник — `docs/evidence/phase-7-cpu-followup/04/audit.json`.

| Слот | Прогрев, с | CPU limit на Pod, m | p95, мс | p99, мс | Среда |
|---:|---:|---:|---:|---:|---|
| 1 | 160 | 2000 | 5,412 | 5,761 | До перехода |
| 2 | 640 | 1000 | 34,164 | 51,103 | До перехода |
| 3 | 640 | 2000 | 5,397 | 5,754 | После перехода |
| 4 | 160 | 1000 | 21,979 | 41,573 | После перехода |

Все четыре измерительных окна удовлетворили SLO. Таблица описывает один блок, в котором смена среды совпала с переходом между условиями. По одному блоку невозможно оценить межблочный разброс, поэтому эффекты и интервалы будут рассчитаны после сбора оставшихся блоков.

## 4.41 Проверка промежуточного среза

В первом прогоне второго блока использованы лимит 2000m на Pod и 160 с прогрева. Обе JVM сообщили `availableProcessors=2`. В прогреве из 64 000 запланированных запросов 63 056 завершились успешно, 895 не стартовали и 49 завершились ошибкой. В измерительном окне завершились все 48 000 запросов. p95 составил 5,393 мс, p99 — 5,745 мс, суммарное среднее потребление CPU — 1,495 ядра. Ошибки, пропуски, OOM и перезапуски в измерительном окне отсутствовали.

Обработчик `research/cpu_followup_results.py` перепроверяет цепочки аудита и пересчитывает p95 по сырым запросам для двух 60-секундных половин. Для пятого прогона получены 5,385 и 5,400 мс соответственно. Срез `outputs/cpu-followup-prefix-05` содержит все 20 запланированных строк, из которых пять имеют результаты. Для каждого из четырёх контрастов доступна одна пара, поэтому доверительные интервалы отсутствуют. Срез предназначен для проверки обработки данных по мере сбора.

## 4.42 Остановка при нарушении временной привязки

В шестом слоте использованы прогрев 640 с и лимит 1000m на Pod. Генератор записал полный журнал трафика, включая 48 000 успешных запросов измерительного окна. Тем не менее проверка временной привязки отклонила измерение: отметка начала снимка среды оказалась на 1,568 мс раньше отметки конца обработки запросов. Контроллер записал `TelemetryError`. В результате есть одна физическая попытка, одна ошибка испытания и ноль принятых наблюдений. Этот исход относится к пригодности данных, а не к результату проверки SLO.

Из кода следует, что снимок вызывается после возврата генератора нагрузки. Генератор переводит значения монотонных часов в UTC относительно стартового якоря, а снимок использует текущее системное время. Такое сочетание допускает расхождение отметок при смещении между шкалами. Конкретная причина смещения в этом запуске ещё не подтверждена. В срезе после №6 метрика p95 для этой попытки отсутствует, а последующие 14 условий обозначены как незапущенные. [Отчёт об отказе №6](../docs/evidence/phase-7-cpu-followup/06/retained-fault.json).

## 4.43 Возобновление после проверки UTC-проекции

В слоте №7 верхняя оценка изменения смещения между опорными показаниями составила 69,609 мс при пределе 50 мс. Этот исход сохранён как сбой измерения. После него контроллер стал записывать промежуточные показания часов и вычислять отдельное UTC-окно для Prometheus. Длительность трафика и задержки продолжают определяться по монотонной шкале. [Отчёт об отказе №7](../docs/evidence/phase-7-cpu-followup-timing-suffix/07/retained-fault.json).

В отдельной стендовой проверке при 400 запросах/с и прогреве 640 с все 48 000 измерительных запросов завершились успешно. По 761 показанию верхняя оценка наблюдаемого остатка UTC-проекции составила 1,245 мс. Аудит воспроизвёл границы окон и проверил основную и дополнительную телеметрию. Этот прогон использовал текущую когорту и проводился вне расписания 20 условий. [Стендовой аудит](../docs/evidence/utc-projection-live-probe/proof.json).

| Слот | Блок | Прогрев, с | CPU limit на Pod, m | p95, мс | p99, мс | Среднее потребление CPU, ядер |
|---:|---:|---:|---:|---:|---:|---:|
| 8 | 2 | 160 | 1000 | 29,579 | 55,898 | 1,511 |
| 9 | 3 | 160 | 2000 | 5,468 | 5,871 | 1,497 |

В обоих измерительных окнах завершились все 48 000 запросов. Покрытие основной телеметрии составило 100%, перезапусков и OOM не было. Слоты входят в разные блоки, поэтому их разность не используется как парный контраст. Для итогового анализа сохраняются идентификаторы блоков, границы смены раннера и статусы обоих отказов. [Аудит №8](../docs/evidence/phase-7-cpu-followup-utc-suffix/08/audit.json), [аудит №9](../docs/evidence/phase-7-cpu-followup-utc-suffix/09/audit.json).

## 4.44 Парные контрасты в третьем блоке

В третьем блоке прошли аудит все четыре условия. При лимите 2000m на Pod p95 составил 5,468 и 5,463 мс после прогрева 160 и 640 с соответственно. При лимите 1000m p95 составил 30,155 и 19,431 мс для тех же длительностей. [Аудит №9](../docs/evidence/phase-7-cpu-followup-utc-suffix/09/audit.json), [аудит №10](../docs/evidence/phase-7-cpu-followup-utc-suffix/10/audit.json), [аудит №11](../docs/evidence/phase-7-cpu-followup-utc-suffix/11/audit.json), [аудит №12](../docs/evidence/phase-7-cpu-followup-utc-suffix/12/audit.json).

| Отношение p95 | Условие | Отношение в блоке 3 |
|---|---|---:|
| 640 с / 160 с | 2000m | 0,999 |
| 640 с / 160 с | 1000m | 0,644 |
| 2000m / 1000m | 160 с | 0,181 |
| 2000m / 1000m | 640 с | 0,281 |

В таблице использованы неокруглённые значения из аудитов. Логарифм каждого отношения образует одно наблюдение для соответствующего контраста. Третий блок даёт по одной паре в каждом контрасте. Для вывода о воспроизводимости и расчёта межблочной неопределённости нужна совокупность пригодных пар по протоколу. [Протокол анализа](../docs/cpu-followup-protocol.md).

## 4.45 Итог дополнительной серии по CPU и прогреву

Все 20 запланированных запусков получили терминальный исход. Аудит подтвердил измерения в 18 слотах. Слоты №6 и №7 сохранились в датасете как сбои временной привязки, без значений задержки. Во всех 18 пригодных прогонах соблюдён SLO. В №20 при лимите 1000m и прогреве 640 с завершились 48 000 из 48 000 измерительных запросов, p95 составила 18,173 мс, p99 — 37,972 мс, покрытие телеметрией — 100%, рестартов и OOM в окне измерения не было.

| Прогрев, с | Лимит CPU, m | Пригодные прогоны | Средняя p95, мс | Выборочное SD, мс | CV |
|---:|---:|---:|---:|---:|---:|
| 160 | 1000 | 5/5 | 30,777 | 6,822 | 22,2% |
| 640 | 1000 | 4/5 | 23,054 | 7,465 | 32,4% |
| 160 | 2000 | 5/5 | 5,525 | 0,150 | 2,7% |
| 640 | 2000 | 4/5 | 5,725 | 0,515 | 9,0% |

Единица парного сравнения — блок из четырёх развёртываний. Для каждого сопоставления приведено геометрическое среднее отношений p95 внутри пригодных пар. Номинальный 95%-й t-интервал на логарифмической шкале рассчитан только для сравнения с пятью полными парами. Он предполагает независимость блоков и приблизительную нормальность логарифмов отношений. Покрытие относится к одному сравнению.

| Отношение p95 | Пригодные пары | Геометрическое среднее | Номинальный 95%-й интервал |
|---|---:|---:|---:|
| 640/160 с при 1000m | 4 из 5 | 0,735 | — |
| 640/160 с при 2000m | 4 из 5 | 1,027 | — |
| 2000/1000m при 160 с | 5 из 5 | 0,183 | [0,141; 0,237] |
| 2000/1000m при 640 с | 4 из 5 | 0,256 | — |

При 160 с прогрева переход к 2000m соответствует отношению p95 около 0,18. Для прогрева 640 с описательная оценка этого отношения составляет 0,26. Переход с 160 на 640 с при 1000m дал описательное отношение 0,735, при 2000m — 1,027. При ограничении анализа блоками 3–5 отношения в том же порядке составили 0,572, 1,038, 0,166 и 0,301. В пятом блоке границы перезапусков задокументированы перед №19 и №20. Результаты относятся к выбранной конфигурации стенда и нагрузке 400 RPS. Вместе с лимитами менялось наблюдаемое JVM число доступных процессоров, поэтому оценка объединяет действие квоты и возможные изменения параллелизма JVM. Данные не обосновывают универсальную длительность прогрева.

![Задержка p95 и парные отношения по блокам](../outputs/cpu-followup-final/cpu-followup.svg)

[Все 20 запусков и исходы](../outputs/cpu-followup-final/runs.csv), [парные данные и хеши журналов](../outputs/cpu-followup-final/summary.json), [финальный аудит](../docs/evidence/phase-7-cpu-followup-slot20/20/audit.json).

## 4.46 Основное сравнение трёх методов

В трёх блоках сравнивались фиксированные настройки, случайный поиск и байесовская оптимизация с гибридным поиском по функции приобретения. В каждой кампании выполняли 12 физических попыток. Перед её началом восстанавливали общую исходную конфигурацию и проверяли идентификаторы свежих JVM. На нагрузке 250 запросов в секунду каждое окно включало 160 с прогрева и 120 с измерения. Всего аудит подтвердил 108 попыток, из которых 104 дали наблюдения, а четыре завершились зарегистрированными сбоями телеметрии. Сбои сохранены в бюджете: один у фиксированного метода, два у случайного поиска и один у BO.

После поиска для каждого метода в каждом блоке фиксировали последнюю принятую контроллером конфигурацию. Её проверяли дважды со свежими JVM и новыми seed. Порог p95 составил 200 мс, доля ошибок ограничивалась 1%, полнота завершения нагрузки должна была быть не ниже 99%. Также проверялись пригодность телеметрии, отсутствие OOM и рестартов. Все 18 валидационных окон выполнили этот набор требований, в каждом успешно обработано 30 000 из 30 000 запросов. Трафик прогрева в этот расчёт не входит.

| Блок | Метод | CPU request, m | Memory request, MiB | R | SLO | p95 в двух окнах, мс |
|---:|---|---:|---:|---:|---:|---:|
| 1 | Фиксированные настройки | 500 | 512 | 0,400 | 2/2 | 5,326 / 5,239 |
| 1 | Случайный поиск | 350 | 512 | 0,340 | 2/2 | 5,276 / 5,277 |
| 1 | BO с гибридным поиском | 300 | 448 | 0,295 | 2/2 | 5,275 / 5,331 |
| 2 | Фиксированные настройки | 500 | 512 | 0,400 | 2/2 | 5,281 / 5,342 |
| 2 | Случайный поиск | 400 | 512 | 0,360 | 2/2 | 5,306 / 5,383 |
| 2 | BO с гибридным поиском | 350 | 384 | 0,290 | 2/2 | 5,376 / 5,383 |
| 3 | Фиксированные настройки | 500 | 512 | 0,400 | 2/2 | 5,354 / 5,340 |
| 3 | Случайный поиск | 400 | 384 | 0,310 | 2/2 | 5,274 / 5,387 |
| 3 | BO с гибридным поиском | 350 | 384 | 0,290 | 2/2 | 5,346 / 5,313 |

На рисунке точки в правой панели соответствуют двум независимым окнам для каждого метода. Соединяющий отрезок показывает наблюдённый диапазон p95.

![Ресурсный компонент и задержка в независимых окнах](../outputs/core-comparison/results.png)

Ресурсный компонент рассчитан на контейнер по формуле $R=0{,}4 C_r/1000+0{,}4 M_r/1024$, где $C_r$ измеряется в millicores, а $M_r$ в MiB. Для каждой пары методов сравнение проводилось внутри того же блока. Снижение $R$ у BO относительно фиксированных настроек составило 26,25%, 27,50% и 27,50%. Относительно случайного поиска оно составило 13,24%, 19,44% и 6,45%. Медианы трёх пар равны 27,50% и 13,24% соответственно.

При фиксированных настройках CPU request был равен 500m, memory request 512 MiB. BO выбрал 300m и 448 MiB в первом блоке, 350m и 384 MiB во втором и третьем. Значения p95 в независимых окнах лежали в диапазоне 5,24–5,39 мс по всем методам. Наблюдаемое преимущество относится к запрошенным ресурсам при заданных ограничениях качества. По этим данным нельзя оценить денежную экономию или вклад гибридного максимизатора отдельно от всего алгоритма BO. Три блока на одном локальном стенде дают описательную оценку.

[Закреплённый план](../docs/evidence/core-comparison-plan/plan.json), [проверяемая сводка и хеши](../outputs/core-comparison/summary.json).


## 4.47 Пилот совместной и раздельной настройки

После основного сравнения проведён отдельный одноблочный пилот. Режимы настройки только JVM, только ресурсов и совместной настройки фиксировали или оставляли изменяемыми соответствующие оси. На каждый режим отведены четыре физические поисковые попытки и два независимых проверочных окна. Всего проведены 12 попыток и шесть окон. Все окна прошли аудит и SLO; в каждом успешно выполнены 30 000 из 30 000 запланированных запросов без учёта трафика прогрева.

| Режим | CPU request, m | Memory request, MiB | R | Снижение R к исходному | Окна с SLO |
|:---|---:|---:|---:|---:|---:|
| Только JVM | 500 | 512 | 0,400 | 0,0% | 2/2 |
| Только ресурсы | 300 | 640 | 0,370 | 7,5% | 2/2 |
| Совместно | 550 | 384 | 0,370 | 7,5% | 2/2 |

Снижение рассчитывали относительно исходного значения R = 0,400 до округления. При настройке только JVM запросы ресурсов фиксированы, поэтому R от неё не меняется. Ресурсный и совместный режимы выбрали разные конфигурации с одинаковым R. В этом блоке дополнительного преимущества совместной настройки по R не установлено. Один блок не позволяет обобщить результат; расширенное сравнение требует повторов с сохранением равных физических бюджетов, замороженных осей и независимой проверки.

[Закреплённый план](../docs/evidence/axis-pilot-plan-20261201/plan.json), [сводка окон](../outputs/axis-pilot/summary.json), [аудиты проверочных окон](../docs/evidence/axis-pilot-validation-20261207/).
## 4.48 Чувствительность результата к весам ресурсов и порогу задержки

Для девяти конфигураций из основного сравнения повторно рассчитан показатель $R(w)=0{,}8[wC/1000+(1-w)M/1024]$, где $C$ представляет запрос CPU в миллиядрах, $M$ обозначает запрос памяти в МиБ, а $w$ задаёт долю CPU в ресурсной части критерия. В основном опыте $w=0{,}5$. Изменение весов после завершения поиска позволяет проверить устойчивость ранжирования выбранных вариантов. Оптимизатор при других весах мог бы выбрать иные конфигурации.

| Доля CPU | Медианное снижение относительно фиксированной настройки | Медианное снижение относительно случайного поиска |
|---:|---:|---:|
| 0 % | 25,00 % | 12,50 % |
| 25 % | 26,25 % | 12,84 % |
| 50 % | 27,50 % | 13,24 % |
| 75 % | 28,75 % | 13,71 % |
| 100 % | 30,00 % | 12,50 % |

В каждом блоке запросы CPU и памяти у варианта BO не превышали соответствующих запросов обеих альтернатив. Поэтому для любой доли CPU от нуля до единицы разность показателей в пользу BO неотрицательна. При учёте одной памяти в третьем блоке BO и случайный поиск дают одинаковый результат, поскольку оба запросили 384 МиБ.

Для оценки чувствительности к задержке отдельно подсчитано число окон, в которых p95 не превышает выбранный порог. При пороге 5,40 мс все три метода сохранили по шесть окон из шести. При 5,30 мс условие выполнили два окна фиксированной настройки, три окна случайного поиска и одно окно BO. Это пороги, выбранные после наблюдения данных для иллюстрации чувствительности. Изначальный порог 200 мс во всех 18 окнах выполнен. Результат по запросам ресурсов сам по себе не доказывает превосходства по задержке.

[Расчёт](../research/core_sensitivity.py) и [значения по блокам](../outputs/core-comparison/sensitivity.json).

## 4.49 План расширенного исследования

Результат пилота допускает два объяснения. В исследованном режиме ограничения качества могли выполняться с запасом при различных размерах кучи. Кроме того, четырёх попыток на режим могло оказаться недостаточно для выявления различий. Для проверки устойчивости результата предусмотрены три новых блока по три режима с бюджетом 12 попыток на каждый режим. В каждом блоке сравниваются совместный поиск, настройка только ресурсов и настройка только JVM. Ключевым показателем служит парная разность ресурсных оценок между совместной настройкой и настройкой только ресурсов при выполнении требований в двух проверочных окнах.

Отдельная серия из четырёх блоков предназначена для оценки вклада способа максимизации ожидаемого улучшения. При одинаковом бюджете физических экспериментов и вычислений на модели сопоставляются случайный поиск по функции приобретения, PSO, BFO и их гибрид. В отличие от прямого случайного поиска в основной серии здесь случайные точки оцениваются на суррогатной модели, после чего выбранный вариант передаётся на стенд. [Протокол и правила обработки](../docs/extended-study.md) зафиксированы отдельно. Результаты пилота не включаются в новые блоки.

## 4.50 Запрошенные ресурсы и измеренное потребление

Дополнительный анализ 18 проверочных окон основной серии показывает, как меняется интерпретация эффекта при переходе от заявок Kubernetes к наблюдаемым метрикам. Анализ проводился после основного сравнения. Критерий выбора конфигурации остался прежним.

В каждом полном отсчёте Prometheus суммировались значения container_memory_working_set_bytes целевых контейнеров двух реплик. Для окна брали максимум этой суммы на сетке с шагом 5 с. Внутри блока для каждого метода усредняли два оконных максимума. Такой показатель характеризует наблюдавшийся рабочий набор памяти. Между отсчётами возможны более высокие значения. Средний расход CPU аналогично определялся по двум оконным средним. Запрос ресурсов в R задаётся для одного контейнера. При одинаковом числе реплик парное относительное изменение R сохраняется.

| Блок | Фиксированная настройка, МиБ | Случайный поиск, МиБ | BO, МиБ | Изменение к фиксированной, % | Изменение к случайной, % |
|---:|---:|---:|---:|---:|---:|
| 1 | 517,02 | 586,35 | 665,90 | +28,80 | +13,57 |
| 2 | 521,13 | 590,61 | 668,86 | +28,35 | +13,25 |
| 3 | 514,43 | 447,96 | 585,32 | +13,78 | +30,66 |

В таблице положительный знак означает рост показателя. Медиана парных изменений наблюдаемого пика рабочего набора для BO составила +28,35 % относительно фиксированных настроек и +13,57 % относительно случайного поиска. При сравнении с фиксированной настройкой изменение среднего потребления CPU составило от −3,53 % до +5,67 % при медиане −0,60 %. Направление изменения CPU зависело от блока.

Для оценки зависимости результата от отдельных блоков поочерёдно исключали один блок и пересчитывали медиану по оставшимся двум. Снижение R относительно фиксированных настроек составило от 26,88 % до 27,50 %, относительно случайного поиска от 9,84 % до 16,34 %. Рост пика рабочего набора относительно фиксированных настроек сохранился во всех трёх пересчётах и составил от 21,06 % до 28,57 %. Полученные диапазоны описывают чувствительность к составу выборки. Для оценки доверительных интервалов и переноса на другие стенды данных недостаточно.

В прикладной задаче уменьшение заявок позволяет планировщику учитывать меньший объём зарезервированных ресурсов. При плотном размещении нескольких сервисов более высокий рабочий набор памяти может увеличить риск нехватки памяти на узле. Поведение при такой конкуренции в данной серии не измерялось. Для отдельной проверки потребуется включить наблюдаемое потребление в критерий отбора или задать ограничение на него до начала поиска.

[Проверяемый расчёт](../research/paired_telemetry.py) и [результаты по блокам](../outputs/core-comparison/paired-telemetry.json).

## 4.51 Промежуточные наблюдения расширенного сравнения

В первом блоке серии axis-repeat завершены две поисковые кампании. При совместной настройке последняя принятая конфигурация задаёт запросы 250 миллиядер и 384 МиБ памяти при лимитах 1700 миллиядер и 896 МиБ. Ресурсный компонент равен 0,250. При изменении только параметров JVM последняя принятая конфигурация совпала с исходной. В каждом режиме проверено десять различных конфигураций за двенадцать попыток. Для каждой кампании получено 360 000 успешных запросов измерительной фазы.

Основной вопрос этого сравнения состоит в том, даёт ли изменение параметров кучи дополнительное преимущество при настройке ресурсов. Обе завершённые кампании сами по себе не позволяют ответить на него. Для вывода требуется результат режима настройки только ресурсов, повторные блоки и независимая проверка выбранных конфигураций. [Промежуточные результаты](../outputs/axis-repeat/search-20261221.json).

## 4.52 Проверка допустимости конфигураций в ходе поиска

Повторное чтение журналов BO-hybrid основной серии показало, что из 36 поисковых попыток 33 удовлетворяли всем ограничениям. Во второй попытке первого блока произошёл сбой телеметрии. Ещё в двух попытках доля успешно обслуженных запросов оказалась ниже порога 99 %. В обоих случаях контроллер отклонил конфигурацию.

| Блок и попытка | Запланировано | Не отправлено | Ошибок после отправки | Успешно | Доля от плана |
|---|---:|---:|---:|---:|---:|
| [2, шаг 4](../docs/evidence/core-comparison-runtime/core-comparison-b002-bo-hybrid/verification.json) | 30 000 | 660 | 0 | 29 340 | 97,80 % |
| [3, шаг 4](../docs/evidence/core-comparison-runtime/core-comparison-b003-bo-hybrid/verification.json) | 30 000 | 737 | 13 | 29 250 | 97,50 % |

Во втором блоке вычисление доли успеха только среди отправленных запросов дало бы 100 %. Отнесение числа успешных запросов к полному плану позволяет обнаружить недобор нагрузки. По одному этому показателю нельзя установить, был ли причиной сам сервис или ограничения генератора.

Эти эпизоды относятся к поиску. Независимые проверочные окна характеризуют уже отобранные конфигурации. В двух завершённых кампаниях axis-repeat все 24 поисковые попытки удовлетворяли ограничениям при постоянной нагрузке. [Журналы пяти кампаний в сводном виде](../outputs/axis-repeat/journal-check-20261221.json).

## 4.53 Раздельный анализ заявок и лимитов

Для интерпретации основного результата рассмотрим попарные изменения четырёх параметров одного контейнера. В таблице из значения, выбранного байесовским оптимизатором, вычитается значение контрольного метода в том же блоке. Положительное число означает увеличение параметра. Расчёт выполнен после основного сравнения по тем же девяти конфигурациям.

| Контрольный метод | Блок | Заявка CPU, m | Заявка памяти, МиБ | Лимит CPU, m | Лимит памяти, МиБ |
|---|---:|---:|---:|---:|---:|
| Фиксированные настройки | 1 | -200 | -64 | +400 | -256 |
| Фиксированные настройки | 2 | -150 | -128 | +700 | 0 |
| Фиксированные настройки | 3 | -150 | -128 | +600 | +128 |
| Случайный поиск | 1 | -50 | -64 | +100 | -640 |
| Случайный поиск | 2 | -50 | -128 | +300 | -512 |
| Случайный поиск | 3 | -50 | 0 | +600 | +384 |

Для разности заявок CPU $\Delta c$ в миллиядрах и разности заявок памяти $\Delta m$ в МиБ изменение ресурсного компонента равно

$$
\Delta R = 0{,}4\frac{\Delta c}{1000} + 0{,}4\frac{\Delta m}{1024}.
$$

Во втором блоке относительно фиксированных настроек вклад CPU равен $-0{,}060$, а вклад памяти $-0{,}050$. В сумме это даёт $-0{,}110$ при исходном $R=0{,}400$, то есть снижение на 27,5 %. В третьем блоке относительно случайного поиска изменился только один из двух компонентов. При одинаковой заявке памяти 384 МиБ снижение заявки CPU на 50m уменьшило $R$ с 0,310 до 0,290.

Относительно фиксированных настроек заявки CPU снизились на 40 %, 30 % и 30 %, а заявки памяти на 12,5 %, 25 % и 25 %. Одновременно лимит CPU вырос с 1000m до 1400m, 1700m и 1600m соответственно. Во всех трёх сопоставлениях со случайным поиском лимит CPU также оказался выше. Лимиты не входят в формулу $R$. Вклад увеличения доступной процессорной квоты в соблюдение SLO нельзя выделить по данной серии, поскольку одновременно менялись несколько параметров. Для оценки этого эффекта требуется сравнение при одинаковых лимитах CPU.

[Аудированные конфигурации](../outputs/core-comparison/summary.json), [парные разности](../outputs/core-comparison/resource-tradeoffs.json) и [код расчёта](../research/resource_tradeoffs.py).
