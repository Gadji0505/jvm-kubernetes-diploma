# ADR 0004 Rollout JVM и закрепление ресурсов

Статус: RolloutActuator, promotion, rollback, process-crash recovery и QoS transition подтверждены на настоящем кластере; 83 unit + 60 HTTP tests и strict types пройдены.

Изменение heap flags требует нового JVM процесса. Закрепление принятого Pod-only resize в spec.template.resources также является настоящим rollout. Эти переходы нельзя выдавать за in-place или бесплатно исключать из оценки поиска.

Rollout intent содержит previous actual Configuration, candidate, baseline/candidate/rollback spec, исходный и применённый cohort, состояния операции и архив прежнего resource-intent. Previous actual config читается из стабильной готовой группы. Rollback spec строится из прежнего шаблона, но с этой фактической конфигурацией, поскольку baseline template может отставать от accepted in-place resources.

Сначала server-side dry-run PATCH получает канонический candidate/rollback spec. Это учитывает преобразования Quantity и defaulting API. Затем один UID/RV-условный PATCH одновременно записывает metadata rollout-intent, убирает действующий resource-intent и изменяет spec. Локальный hash-chain журнал fsync сохраняет намерение до записи. Неизвестный исход проверяется чтением; подтверждённый конфликт версий допускает ограниченный re-read с новой проверкой binding.

Оба актуатора используют общий operation_lock одной Lease. Pending rollout запрещает in-place mutation. Pending resource trial запрещает rollout. Completed rollout с более новым resource-intent передаёт recovery InPlaceActuator, чтобы не перезаписать принятую последующую конфигурацию устаревшим rollout state. Архив resource-intent не восстанавливается как активный после смены spec: прежний spec fingerprint уже недействителен.

Readiness проверяется по updated/ready/available replicas и фактической JVM конфигурации всех owned Pod. Если template действительно изменился, старые Pod/JVM IDs не принимаются как новая готовая группа. Для канонически одинаковой конфигурации новые Pod не требуются. Applied ещё не означает accepted по SLO; accept пинит именно применённый cohort и restart counts.

Rollback и recovery переходят через durable rolling_back/rolled_back. Отказ rollout, deadline, Lease/VPA conflict или внешнее изменение spec не превращаются в успешный результат. Availability samples сохраняют unknown как null. Они являются состоянием Deployment при опросе, а не доказательством HTTP availability или нулевого service disruption.

JVM options обрабатываются по модели Java 21 parse_options_buffer: пробельные границы и одинарные/двойные quotes, без shell evaluation. Неизменяемые raw tokens сохраняются; Xms/Xmx заменяются на месте, повторы удаляются. Конфликтующие option sources и нелитеральный JAVA_TOOL_OPTIONS отвергаются до мутации. Image, replicas, strategy, прочие env и дополнительные resource keys сохраняются.

Источники: Kubernetes Deployment documentation; OpenJDK jdk21u src/hotspot/share/runtime/arguments.cpp parse_options_buffer. Evidence normal57011094abaf, quota1adafbd62657, crash4502583af72c и qos e2cd6c2b3e3d. Новый процесс восстановил previous heap/template после os._exit(23), используя новый Journal и Lease; recovery с ожиданием TTL занял около 50.64s. Post-rollout collector95e03d873aa6 PASS: 800/800 requests, 9/9 points, max source age6.279s. Evidence phase-5-rollout-tests.txt и phase-5-jvm-options-live.json дополняют проверку текущего кода. Это не подтверждает завершение online controller, VPA baseline или сравнительных экспериментов.
