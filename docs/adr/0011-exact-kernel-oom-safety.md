# ADR0011: точные kernel OOM kills в физической пробе

Дата:2026-10-21. Java sensor и Docker child fault проверены; Python runtime/ledger/controller реализованы:148unit+121HTTP PASS,strict0.

Неизменные containerID/JVM UUID/restartCount доказывают отсутствие основного container termination, но не исключают убитый дочерний процесс. Реальный fault aedccfb06f14 подтвердил этот случай. CgroupMemoryEvents читает свежий memory.events.local через собственные unified membership/mountinfo; unknown/missing/malformed sensor возвращает unavailable/null, Prometheus counterNaN. Scope local объявлен явно. Политика проверяет oom_kill, а не округлённый Prometheus increase и не количество событий oom.

PodRuntime сохраняет optional MemoryEvents отдельно от static equality, чтобы динамический счётчик не ломал resource apply/recovery. Snapshot остаётся доступным при пропавшем sensor; RuntimeSnapshot.memory_events и window_to требуют достоверные counters. Монотонность oom/oom_kill/max/source clock и совпадение cgroup source обязательны. OOM delta вычисляется отдельно для каждого неизменного Pod/container/JVM, затем суммируется. Окно kernel safety охватывает warmup/measure/drain; performance quantiles относятся к measured traffic.

До любой новой мутации сохраняется pre-apply runtime. Для сохранившегося процесса проверяется delta через применение. Для нового rollout container требуются restartCount0 и lifetime oom_kill0: ранний OOM нельзя скрыть началом отсчёта после readiness. Historical cumulative kills существующего baseline допустимы, проверяется новая delta. Сбой до полного измерения не создаёт числовой score.

TrialLedger schema4 сохраняет actual initial MemoryEvents в applied event рядом с cohort/restarts. Schema3 не мигрируется автоматически: у неё нет требуемого доказательства; исходные файлы сохраняются. Before learning, включая reopening decided accept, fresh counters сравниваются с durable initial values. Рост/missing/reset/source change отзывает keep_candidate и запускает rollback. Сам rollback не зависит от доступности sensor.

Валидный результат окна с kill>0 обучает constraints после rollback. Пропавшие данные создают model.fail. OOM после закрытого измерительного окна вызывает отдельный safety revoke, сохраняя исходный measurement и learning verbatim; он не переписывается в искусственный kill внутри прошлого окна. После model resolution veto уже невозможен. Проверки являются bracket observations, не непрерывным realtime OOM monitor и не гарантией будущей безопасности.

Targeted evidence:36parser/file/KubeHTTP PASS;6controllerOOMHTTP PASS;2applyOOM+1migrationPASS,strict0. Full regression phase-6-oom-controller-regression.txt148unit3.554s+121HTTP218.112sPASS,strict0. Новый Kubernetes E2E требует отдельного evidence; протокольные metric fixtures не являются сравнительными JVM результатами.
