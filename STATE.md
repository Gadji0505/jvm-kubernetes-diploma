# Состояние разработки

Дата: 2026-10-29, Europe/Moscow. Цель активна; диплом целиком НЕ завершён.

Полное задание: [docs/assignment.txt](docs/assignment.txt), оригинал — C:/Users/User/.codex/attachments/92f4ebbd-b94e-4873-8a5c-e915ba693418/pasted-text-1.txt. При продолжении прочитать его, STATE, ROADMAP и git status. Предыдущие подробные записи сохранены без потерь в [архиве STATE](docs/state-history/2026-10-29-before-cpu-results.md); устаревшие LIVE/NEXT внутри архива не являются текущими указаниями.

## Current Phase & Step

START фаза7 CPU2M preparation: CPU1M checkpointbc7645a/242e7bc завершён; живых handles/writers нет. До новой нагрузки реализовать и проверить независимую классификацию calibration outcomes: accepted, valid SLO rejected (всё ещё observation), invalid data/model failure, unmeasured failure и safety revocation. Подготовить frozenCPU2M/staticB3seed37/200-400-800RPS40warm60measure, preflight/probes/storage, затем отдельный Job один раз. Engine819e не менять.

Исходные данные: docs/evidence/phase-7-cpu-pilot,12files23565197bytes/gzip2990279bytes. Подтверждены31000warmup+46500measured successes, fixed2JVMcohort/actual12851250010005121024,13/13fresh steps/kernelOOMdelta0/restarts0. На400RPS CPUmean0.79667986cores=39.83399%limit2; throttle0 в сохранённых samples. В первом окне GC counters подтверждённо0: Measurement convention0 не является оценённым percentile0ms; график не рисует эту точку.

CPU preparation (plan/probes/frozenZIP/config/start metadata) и outcomes/auditor/figure/note57–58 сохранены в commitbc7645a. Никаких измерительных/optimizer source edits819e не было. STATE сокращён до актуальных указаний; полная прежняя история сохранена и её byte identity проверена перед заменой файла. CPU2M preparation выполнена: свежий actualpreflight,2API probes подтвердили2M/allocation0/retain0; hostfree38435119104bytes, guestPV1003473051648bytes отдельно. Plan/config/seal/manifest ZIP закреплён до Job; canonical42679400a3e1d2717a1dbc1fc6a92a4093207b3d791bfb62776faec300205360. Job ещё не создан. Следующий шаг — foundation, commit подготовки, затем create once и UID observation.

## Completed

- Программная основа: typed domain/SLO/objective, настоящий GP(RBF/Matérn)/EI/UCB/online ask-tell, direct static/random/PSO/BFO/hybrid с физическим budget/per-row WAL и replay; Java21 target, open-loop load generator, Prometheus collector, Service route/UID attribution.
- Реальная инфраструктура: kind3nodes, Helm, Prometheus/Grafana/OTLP, RBAC/QoS, in-place/rollout actuator, cooperative Lease, safe rollback/recovery. Проверены actual OOM, Prometheus outage, SIGTERM/hard crash. Это functional evidence, не полное сравнительное исследование.
- Direct functional traces static/random/PSO/BFO/hybrid: actual raw/replay/kernel/route и независимые PSO/BFO/hybrid equations. Hybrid resume сохранил byte-exact prefixes initial safety-stop. SmallB6/20RPS не доказывают superiority или поздние reproduction/dispersal стадии.
- Streaming export fa67138/ddf8542: readonly tokenless helper/shared nonblocking flock, exec binary stdout/receipt/CRC/strict paths/staged publish/APIUID cleanup. Проверены2real sessions,80MiB entropy transport (не JVM dataset), Linux5guards/API2guards. Legacy exporter сохранён.
- MIXED pilot b8765e9/b283251:155000successes, fixedcohort, independentPromarithmetics/sealedplan/CSV/scientificPNG/SVG, no causal/algorithm advantage claim. Request-only B97@800 projection~2.27GB отдельно от измеренного размера.
- CPU1M pilot verified и committedbc7645a:77500successes, sealedworkload/header audit, actualfinalkernel, zero-GC-vs-missingdata tests, CSV/PNG/SVG/provenance/QA. Не считать сравнение алгоритмов выполненным.

Точные исторические commit IDs, Job UIDs и ограничения прежних этапов находятся в архиве STATE и docs/evidence. Старые BO sessions имеют другой frozen image/source; их нельзя возобновлять новым runtime или при отличной durable safe configuration без корректного восстановления.

## Test Status

- Последний полный unit run: python -m unittest discover -s tests/unit —211PASS8.178s (docs/evidence/phase-7-cpu2-preparation-unit-suite.txt). CPU2M classifier strict0errors/targeted4PASS; первые диагностические ошибки strict сохранены и исправлены.
- TargetedCPU4+MIXED4 auditor checks:8PASS0.297s, real records и повреждённые копии; source не изменяется.
- Strict Pyright: расширенный verify_pressure_pilot/audit_prometheus_window0errors; оба renderer через pyright-analysis.json0errors.
- Реальные CPU genericraw/count/quantile/kernel/route/hash-chain/model/ledger audit и API/JVM/kernel finalstatePASS; frozenplan/header/PromarithmeticsPASS.
- CPU scientificPNG/SVG visuallychecked: читаемые4панели, units/scales/no clipping, no-GC point absent, no inventedCI; hashes/source unchanged. Аналитические dependencies изолированы от engine NumPy2.3.5.
- Последний foundation после docs/консолидации —PASS0errors,60notes; stageddiffcheckPASS передbc7645a.
- Новый полный core HTTP regression в этом шаге не запускался. История прежнего intermittent temporal-bracket failure сохранена; root cause не объявлен исправленным, границы/quality guards не ослаблять.

## Obsidian Sync

61Markdown notes. Note59_CPU2M_калибровка_и_исходы добавлена с outcome semantics и подтверждённой подготовкой; MOC/README/thesis4.22 синхронизированы. CPU notes57_CPU_профиль_и_новая_лестница (startup и подтверждённые parameters) и58_CPU_результаты_и_нулевые_GC_события (actual results/zero-events interpretation) committedbc7645a. Note57 statuscompleted; MOC/README/thesis4.20–4.21 и research protocol draft синхронизированы/foundationPASS. Полный построчный walkthrough/defense prep ещё не закончен.

## Next Immediate Action

1. CPU1M checkpointbc7645a завершён. Не повторять его подготовку/Job/export/observer/commit; перейти кCPU2M подготовке ниже. unrelatedlab_energy не трогать. Живых handles нет.
2. Следующий эксперимент — отдельный bounded CPU2M knee pilot: source maxCpuIterations2000000, proposed rates200/400/800RPS, staticB3seed37,40warm60measure, allocation0/retain0, тот же independentbaseline. Сначала проверить actualpreflight/headroom/terminalwriters/VPAOff и recorded2M acceptance probes, затем frozenplan/config/ZIP ДО создания NEWsession/Job; pinned07b03/source819e.
3. До нагрузки подготовить правила audit successful prefix и возможной failed attempted calibration. Последняя ступень может нарушить SLO/quality: сохранить actual attempt count/raw/error/decision/rollback, не продолжать слепо и не ослаблять successful-sweep verifier ради PASS. Никаких fakeMeasurement/J/CI. У текущего CPU plot фиксированная серия1M; не использовать его title/labels вслепую для2M.
4. Создать Job один раз, сохранитьUID, наблюдать именно его. Timeout наблюдения не terminal. Во время measurement не выполнять новые host builds/tests; только лёгкое ведение документации/read-only observation. После terminal stream export и independentauditactualoutcomes.

Не повторять завершённые MIXED/CPU1M sweeps, initialization, export stress fixtures или закрытые observer65536/66449. Новая CPU2M Job ещё НЕ создана.

## Runtime и команды

- Workspace: C:/Users/User/Documents/ChatGPT/Дипломная 2. UTF8 PowerShell/Python и кавычки обязательны.
- Python: C:/Users/User/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe. Engine PYTHONPATH=.tools/python;src/optimizer-engine;src/load-generator;tests/unit. OPENBLAS_NUM_THREADS=1, PYTHONUTF8=1.
- Analysis: .tools/analysis, Matplotlib3.11.2/NumPy2.5.4 отдельно; artifacts/figures/*/requirements.lock. Engine NumPy остаётся2.3.5, Linux runtime pinned.
- Kube ONLY: --kubeconfig artifacts/runtime/kubeconfig-kind.yaml --context kind-jvm-opt, namespacejvm-opt, Deploymentjvm-platform-target. После рестарта Docker saved profile не доказывает readiness; проверять actualAPI/JVM/kernel.
- SourceSHA819e2b06d08eb592ee7f860b259a3760f9f18e99e18947400a139a4cecba426b.
- Pinned image docker.io/library/jvm-opt-optimizer@sha256:07b03d4f1f43ea3499c2882930173535636eb51cf85baad3f73cff8f7b109586.
- Runtime provenance: docs/evidence/phase-7-direct-runner-import.json и phase-7-direct-runner-image-check.json. Streaming: scripts/export_optimizer_stream.py --session NAME --output NEWdirectory --provenance ...import.json. После export обязателен generic verifier с этим image-check.
- Defaultactualsafe128/512MiB heap,500/1000mCPU,512/1024MiB RAM на Pod; читать actual перед новым run. VPAOff при optimizerwriter. Три kind nodes разделяют одну12CPU/7.4GiB DockerVM, не независимые физические машины.
- Docker/Kube/asyncio и .git writes требуют require_escalated. Localgit branchcodex/jvm-online-optimization; commit identity только command-local Codex/codex@localhost, gc.auto=0 во время экспериментов. Глобальные config/ACL не менять.

## Обязательства до завершения всей цели

Полная исходная цель сохраняется: законченная Java21/onlineBO+GP+hybrid система, loadgen, Kubernetes/Prometheus/Grafana/OTLP, QoS/RBAC/VPA/in-place, WAL/Lease/recovery/safety, meaningful tests, воспроизводимые controlled comparisons и весь академический/учебный пакет.

Осталось: CPUpressure knee; allocation/GC/warmup и independent fixed-rate repeats/variance; protocol freeze/equalbudgets/seeds/initializationcontrols; direct+BO+VPA comparisons; JVM-only/resources-only/joint ablations; stationary/nonstationary/drift; independentvalidation/CI/effect sizes/sensitivity; scientificCSV/XLSX/figures; итоговые главы00–06/заключение/проверенные первоисточники; полный line walkthrough/defense; DOCX/PDF export с визуальнойQA; clean-environment launch/fullregression и требование-по-требованию R01–R18 audit.

Storage до main: CPU request-only projectionB97@800~2.29GB против PVCrequest1GiB; request не доказанная physical quota. Нужны actualPV/host capacity, verified compressed archives/rehydration/retention без удаления единственной копии данных. Нельзя подменять research outcomes маленькими functional traces или transport corpus. Превосходство алгоритма не доказано. Goalcomplete только после всех исходных требований и проверок.
