# Целевой Java сервис

Java 21, Spring Boot 3.5.16. Приложение создаёт воспроизводимую CPU/allocation/retention нагрузку на HTTP-запрос и экспортирует JVM/workload метрики через Micrometer Prometheus и отдельный OTLP registry.

Из корня проекта:

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:MAVEN_OPTS = '-Dfile.encoding=UTF-8 -Dsun.stdout.encoding=UTF-8 -Dsun.stderr.encoding=UTF-8'
mvn -B -ntp "-Dmaven.repo.local=$((Get-Location).Path)/.tools/m2" -f 'src/target-service/pom.xml' verify
java '-Xms64m' '-Xmx256m' '-XX:+UseG1GC' -jar 'src/target-service/target/target-service-0.1.0.jar' '--server.address=127.0.0.1'
```

После старта:

```powershell
Invoke-RestMethod 'http://127.0.0.1:8080/work?profile=MIXED&allocationKib=1024&blockKib=64&cpuIterations=10000'
Invoke-RestMethod 'http://127.0.0.1:8080/configuration'
Invoke-WebRequest 'http://127.0.0.1:8080/actuator/prometheus'
```

Профили: CPU (без payload allocation), ALLOCATION (без дополнительного CPU loop), MIXED, RETENTION (с ограниченным FIFO удержанием). retainKib разрешён только для RETENTION. По умолчанию FIFO ограничен 64 MiB; это bounded live-set, а не бесконечная утечка. Все величины payload — KiB, суммы в ответе — bytes. При недопустимых параметрах возвращается 400; при полном concurrency limit — 429.

Здоровье: `/actuator/health/readiness` и `/actuator/health/liveness`. `JVM_RUN_ID` задаёт prefix; JvmIdentity добавляет UUID процесса. Итоговый common tag `jvm_run_id` совпадает с `/configuration.jvmRunId`. Он не меняется при in-place resize и отличается от controller trial ID. `/configuration` также показывает фактический heap, Java version и collectors. DELETE `/retained` очищает только искусственно удерживаемые объекты тестового приложения; запускать между испытаниями после drain.

Проверка готового JAR: `python 'scripts/smoke_java.py'`. Она запускает собственный процесс на localhost со свободным портом, проверяет 32 запроса и метрики и завершает этот процесс.

Dockerfile использует JAVA_TOOL_OPTIONS для передачи startup JVM flags через стандартный механизм JVM. Команда ENTRYPOINT не применяет shell expansion. Образ и его digest проверяются отдельным контейнерным тестом; локальный JAR smoke не заменяет этот тест.

OTLP по умолчанию выключен для локального JAR. Для отправки в свой Collector задаются OTLP_METRICS_ENABLED=true, OTLP_METRICS_URL=http://HOST:4318/v1/metrics и OTLP_METRICS_STEP=5s. Resource service.instance.id равен тому же JVM UUID; Kubernetes metadata передаётся отдельно через POD_UID/POD_NAME/POD_NAMESPACE. Transport uses1s connect/2s read budgets, cumulative counters и seconds-based histograms. Подробности и реальные проверки: [OTLP/Collector](../../infra/monitoring/otel/README.md).

`/configuration.memoryEvents` читает реальные cgroups v2 `memory.events.local` через `/proc/self/cgroup` и mountinfo. Поля oomEvents/oomKills/maxEvents — cumulative kernel integers, scope явно local. При Windows/cgroupv1/отсутствии/невалидном файле `available=false`, counters=null и причина указана; нулевые события не выдумываются. Prometheus counters `workload_cgroup_memory_oom_kills_total` и `workload_cgroup_memory_oom_events_total` получают те же свежие файлы; при недоступности NaN, availability gauge0. Kernel oom_kill и Java OutOfMemoryError различаются.

Реальный fault test: собрать image `jvm-opt-target:0.1.0-oom`, затем запустить `scripts/smoke_cgroup_oom.py --javac '<JDK21 javac.exe>'`. Он создаёт только собственный контейнер с512MiB limit/no swap, запускает ограниченный memory hog с повышенным oom_score_adj и проверяет kernel/HTTP/Prometheus kill counter. Child погиб с137, основная JVM сохранила identity и restart0; cleanup подтверждён. См. `docs/evidence/phase-6-child-oom-aedccfb06f14.json`. Это локальный Docker proof; новый Kubernetes controller должен отдельно использовать counters и выполнять safety rollback.
