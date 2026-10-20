# 4. Экспериментальная проверка и результаты

## 4.1. Среда и границы представленных данных

На данном этапе получены функциональные результаты настоящего стенда, включая первую online baseline-пробу. Сравнительные серии алгоритмов и статистическое доказательство преимущества пока не выполнены. Функциональную работоспособность нельзя отождествлять с эффективностью выбранной стратегии поиска.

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

## 4.5. Интерпретация и ограничения

Проверка подтверждает совместное исполнение CLI, real Service traffic, SA/TLS Kubernetes access, свежей JVM/cgroups telemetry, durable ledger и принятия baseline. Она не подтверждает улучшение ресурсов, качество posterior GP, способность справляться с нестационарной нагрузкой, восстановление нового controller после физической аварии в Kubernetes или превосходство над static/random/direct/VPA baselines. Для этих утверждений необходимы самостоятельные измерения.

Один короткий trial при20RPS не даёт доверительного интервала превосходства. Оба worker разделяют Docker VM и физический host; фоновые процессы и cache/JIT/GC состояния могут влиять на результат. Service proof не измеряет баланс backend. Warmup40s выбран как функциональный протокол, а не доказанная для всех нагрузок граница стационарности. Сравнительный эксперимент должен заранее определить бюджеты/контексты/seeds/reset protocol, одинаковые физические пробы и независимую validation load, после чего учитывать все успешные и неуспешные попытки.
