# Состояние разработки

Дата: 2026-10-31, Europe/Moscow. Цель активна; диплом целиком НЕ завершён.

Полное задание: [docs/assignment.txt](docs/assignment.txt), оригинал — C:/Users/User/.codex/attachments/92f4ebbd-b94e-4873-8a5c-e915ba693418/pasted-text-1.txt. При продолжении прочитать его, STATE, ROADMAP и git status. Предыдущие подробные записи сохранены без потерь в [архиве STATE](docs/state-history/2026-10-29-before-cpu-results.md); устаревшие LIVE/NEXT внутри архива не являются текущими указаниями.

## Current Phase & Step

RESULT instrumentation inventory and supplementary archive: Docker Desktop was stopped; started hidden, daemon29.8.2 / three Ready nodes verified. 55 terminal Jobs, zero active Jobs; only two target Pods Running in jvm-opt, VPA Off. Current target restartCount1 after environment restart: not a fresh experimental cohort. Both endpoints export jvm_compilation_time_ms_total; cpu.max=100000/100000. Historical Prometheus retained old run series despite configured retention1d: archived 60 query responses for all ten original 160s references with exact historical Pod/JVM IDs, original audit/operations SHA, query times/ranges and response SHA. Receipt status CAPTURED_NOT_YET_AUDITED; freshness/counters numerical audit is NEXT, not complete. No workload traffic/optimizer Job created; old 30 outcomes unchanged.

RESULT reference-window diagnostics: analysis/warmup_diagnostics.py / outputs/warmup-diagnostics. Все 10 reference runs, 220 request bins и 130 original metric points сохранены с source SHA; counts/p95 каждой фазы независимо сверены. CPU measured bins p95 5.53–54.87ms, scheduler lag p95 1.098–1.135ms; client elapsed также меняется. CPU sample sum 1.297–1.634cores, max Pod throttled-period fraction0.6409; это не lost-wall-time fraction. Причина не идентифицирована, JIT/individual-GC timeline отсутствует. Порог и итоговый отказ выбора прогрева не менялись. Statistics checkpoint26c6f9c / 304 staged source blobs PASS. Новых Jobs/traffic нет.

RESULT postcollection statistics: все 30 запусков сохранены и включены в анализ (26 accepted, 4 SLO rejected). Целостность коллекции PASS: 60 различных target Pod UID, 30 Job UID, raw 412212147 bytes / export archives 52412765 bytes. Analysis: analysis/warmup_statistics.py, outputs/warmup-analysis/{statistics.json,runs.csv,report.md}. Warmup НЕ ВЫБРАН: CPU/160 median half difference 23.61% > frozen 5%; ALLOCATION/160 1.92%. SLO-pass всех 160s runs не равен устойчивости измерений. Неясный в протоколе знаменатель разницы половин раскрыт; обе конвенции дают отказ CPU reference. Main comparisons/ablations/drift и диплом целиком не завершены. Измерительные Jobs в этом шаге не запускались.

BATCH TERMINAL: execsession95269 завершён0; все30slots audited, последнийcommitdb06ef1. Никакихlivehandles. СтарыеLIVEзаписинижеисторические,неповторятьbatch/Jobs. Сейчаснужнынезависимаяцелостностьвсейсерии,статистика,relatedwork иfullgoalremaining.

<!-- WARMUP_BATCH_START -->
Batch collection: 30/30 audited, last slot30 safely completed. Сохранены raw/proofs/Obsidian; remaining0. Следующий slot разрешает только sealed executor. Основной goal не завершён.
<!-- WARMUP_BATCH_END -->

RESULT sealedwarmupslot1fullyaudited: JobUID3963ef8d-3319-4da2-b164-b6aeca6eaffd Complete/exit0/restart0; process82828closed0. ALLOCATION16MiB200RPS/warm160,measure12000successes/failedropped0;warmup32000scheduled/31809successes/191dropped. Lag6.726583s,CPU0.567396609cores/p955.527813ms/GCp992.830377ms. Fullinit/create/WAL/watch/export/generic+specializedauditPASS,hostledger.slot_audited/safeTrue.8sourcefiles13107525bytes/gzip1679516. Actualtrace regression/fullunit256PASS12.340s(handle10385closed0). Note74/MOC/README/thesis4.31sync. Code/protocolsealed,remaining29slotsnotrun. No livehandles.

HISTORY firstslotstart: PREseal docs/evidence/phase-7-warmup-execution-seal.json созданпослеcommit68fa2d3; process82828 выполняетfirstslotwarmup-7-b1-alloc-w160 черезWAL/init/create/watch/audit. Неизменятьscripts/coreпослеseal. Неhosttests/buildsвовремяmeasurement. JobUID3963ef8d-3319-4da2-b164-b6aeca6eaffd recordedafterinit; pollprocess82828/sameUID, timeoutnotterminal.

START unifiedexecutor prepared/tested: execute_warmup.py modes seal/run/reconcile,actualmetadatareceipts+init/lag/cohortafterrunaudit. Fullunit255PASS11.754s,последнийPod/logguardtargeted4PASS2.859s,strict0errors;note73/MOCsynced. NextcommitthenPREseal+actualfirstslot.

START unifiedexecutor: PREseal/code/runtimebinding→initadapter→CM/Job singlecreate WAL→sameUIDwatch→export/generic+specializedaudit. Tests/read-only beforefirstseal; no newJobs untilcheckedintegration.

RESULT initializeradapter: warmup_initialization invokesproductionpreflight/operator192→128/Leasehelpers,exclusiveconfigs/reports/journals/logs,archive/session/phaseguards; verifyactualreports+Journalterminal+freshcohort/resources/finalpreflight,proofSHA,lag0..60. Failed/interruptedoperatorartifactshaltforexplicitrecovery,nooverwrites/blindapply.5testsPASS0.089s(actualoldoperatorartefacts+negativecopies),strict0errors,fullunit251PASS(phase-7-warmup-initialization-unit-suite.txt,handle45488closed0). Note72/MOC/thesisarchitecture synced. No newrollouts/Job/measurements; actualsealedexecutor/APIcreate/afterrunlagoutcomeauditstillpending.

RESULT hostexecutionWAL: warmup_execution_ledger.ExecutionLedger implementsbinding5SHA/30sessions,fsyncedstrictstages/initcohort/time/CMintentattemptUID/JobintentattemptUID/terminal/audit,fault+explicitremediation. Close/reopen/byteprefix,duplicateattempt,bindingchange,unsafeadvance,reusedcohorttests5PASS0.174s;strict0errors;fullunit246PASS(phase-7-warmup-ledger-unit-suite.txt,handle86662closed0). Note71/MOC/thesisarchitecture synced. No APIwrites/newwarmupJobs. Completeinitializer/launch/lag/audit/finalsealintegrationещёвработе.

RESULT warmup_job_control: strict63entry/62hash/30policy+manifest reconstruction; actualJob/ConfigMap reconciliation supportsintent/attempt/UID,observe/terminal/createprecondition, noauto-recreateafteruncertainattempt. KnownConfigMapvolume admissiondefault420 normalizedexplicitly; otherchangesfail. RealpastJob/ConfigMaptests5PASS0.185s + finalfullunit241PASS(phase-7-warmup-controller-unit-suite-final.txt);strict0errors. ReadonlyAPIinspectionfirstslotJobabsent/0createdobjects. Note70/MOC/thesisarchitecture sync. Handles44192/78175completed0; no livehandles. Fullinitialization/WALcreation/executionsealNOTimplementedyet.

RESULT warmuprevision2/preparedbundle: factorytestsвыявилиinvalid10s (warmup>=rate30+step5). Guardнеослаблен; ДОлюбыхданныхprotocol/schedule revised40/80/160,pairedreference160;v1архивированdocs/state-history/warmup-protocol-v1. Current schedule phase-7-warmup-schedule-v2.json/1380000plannedarrivals.30strictpolicies/manifests preparedZIP63entries/index62hashes;8testsPASS0.503s/strict0errors;serverdryrun60objectsPASS/0createdJobs. Fullunit236PASS (phase-7-warmup-preparation-unit-suite.txt,handle40281closed0). Note69/MOC/thesis4.30 synced. No livehandles. Executiondriver/finalsealещёнеготовы.

RESULT warmup/repeats protocol+typed schedule: docs/warmup-repeat-protocol.md/phase-7-warmup-schedule.json,5blocks×2workloads×3warmup10/40/80=30plannedfreshJVMruns. Trafficpairedseeds/order79031/failureaccounting/statunit/approxCIassumptions/5%engineeringselection/lag0..60s definedbeforedata. Generator4testsPASS0.001s,strict0errors; fullunit232PASS (см.phase-7-warmup-design-unit-suite.txt). Executiondriver/30configs/manifests/finalsealещёнеготовы, Jobsне созданы. Note68/MOC/thesis4.29/references sync. No livehandles.

RESULT scientificallocationfigure: standalonePNG300dpi3540x2520/SVG/provenance/lock в artifacts/figures/allocation-pilot. Puredatahelper independentlymatches6inputSHA/proof/rawPrometheus/12CSVcols; exact18plottedvalues, noCI/smoothing. Actual+corruptedcopytests4PASS0.050s;stricthelper/renderer0errors; fullunit228PASS9.382s(handle72177closed0);visualQA/dimensions/sourcehashPASS. Note67/MOC/README/thesis4.28 sync. No livehandles/measurement.

RESULT allocation tabular export: outputs/allocation-analysis/allocation-calibration.xlsx иCSV созданыbundledartifact-tool,2sheets/3rawrows/24formulas. SourceSHA validated, count/CPUlimit perturbation updatesoutputs+exactrestorePASS, formulaerror scan0, OOXML/noerrorcells/CSV4x12roundtripPASS,2sheet visualQA. Исправлены Windows separator sourceSHAundefined иCSVquotedheaders; finaloutputsPASS. QA/provenance рядом, nativeExcelrecalc не проверен. Note66/MOC/README/thesis4.27 sync. Scientificallocation PNG/SVG ещё не созданы; основнойgoal не завершён.

RESULT allocation7-3 accepted: JobUID1a6004a6-fecd-45b7-a0a6-5ae79ba12016 Complete09:19:06Z; observer82206 closed0. Export8files6170179bytes/gzip761568; genericraw/replay/runtime/kernel/route+actualtarget+frozenheader/context/Prometheus/predecessor/cohort/order auditPASS. Все3sessionsaccepted/60000successesincludingwarmup, nofailedropped/restartsOOM/coverage1. CPU16MiB0.606046446cores/p955.766194ms/GCp992.856869ms. GCcounterincrease estimates172.37/682.92/1480.39 independentlyhistogramchecked. SummaryJSON/sourcehashes note65/MOC/README/protocol/thesis4.26 sync; fullunit224PASS9.358s (handle75583closed0). No livehandles.

RESULT allocation7-2 accepted: JobUID62f6b81b-b3b2-492a-8aec-2075025dbfb3 Complete09:14:37Z; observer6906 closed0. 8000warm+12000measured successes/failedropped0/coverage1/restartsOOM0. CPU0.258321557cores/p953.306632ms/p994.160330ms/GCp992.094875ms. Export8files6176356bytes/gzip764051; genericraw/replay/pinnedruntime/kernel/route+actualtarget+frozenheader/Prometheus/outcome/predecessor/cohort/order auditPASS. Test8PASS0.131s; note64/thesis4.25 sync. No livehandles;7-3 notcreated.

RESULT allocation-7-1 accepted: UID1ff4d9f7-8988-4166-9af7-c58fb46a8198 Complete2026-10-30T09:09:49Z. Observer4151 closed0; fullunit72655 closed0. No live handles.8sourcefiles6174684bytes/gzip757040; genericraw/replay/pinnedruntime/kernel/route, actualtarget и allocationfrozen-window auditPASS.1obs/0fail;8000warm+12000measuredsuccesses, failed/dropped0; coverage1/restartsOOM0. p952.417263ms/p993.618519ms, CPU0.249228763cores, GCp993.035276ms. Note64/thesis4.24 синхронизированы.

START allocation auditor: общий verify_calibration_window и frozen/session/terminal/predecessor audit реализованы; strict0errors. Fullunit72655 завершён0:221PASS9.675s, strict0errors; note64/MOC синхронизированы. Allocation Jobs пока не созданы; послеPASS первыйcreateonce/UID observation.

RESULT allocation preparation: fresh preflightPASS;6API probes подтвердили allocation1024/4096/16384KiB/cpu0/retain0 на обоих JVM. Host/PV space gatePASS. Созданы3strictstaticB1seed41/200RPS configs и pinned07b03 manifests; CLI3checksPASS,server3dryrunsPASS. Snapshot/plan/config/manifest hashes independentlyPASS (phase-7-allocation-preparation-proof.json). Ни одного allocation Job не создано. Первый ошибочный unused import завершился до файловых изменений; исправленный вызов и все последующие проверкиPASS.

RESULT cohort refresh: оба production Lease/RolloutActuator operator initialization PASS/new_podsTrue/no_traffic, Xms128→192→128MiB. Документы phase-7-cohort-refresh-192/128.json/jsonl; temporary192config сохранён в evidence. Independent journal/UID/restart/OOM proofPASS, финальный phase-7-allocation-preflight.jsonPASS baseline128/512/500/1000/512/1024 и новые2PodUID. Intent не удалялся; историческийpreflight был только expectedconfig/DeploymentUID и actual recover перепроверялся live. Никаких новых Job/measurement или живых handles28224/68231 нет.

RESULT фаза7 allocation/GC protocol preparation: docs/pilot-allocation-plan.md фиксирует ALLOCATION1/4/16MiB при200RPS,3отдельных последовательных staticB1 sessions/seed41/40warm60measure/retain0/block64KiB, stop всей лестницы при first rejection. Новых runtime configs/Job/results нет. Docker был выключен, запущен штатный Docker Desktop; daemon29.8.2 и все3kind nodesReady подтверждены. Fresh preflight отказал на restartCount/ready gate после восстановления; guard не ослаблен. Evidence phase-7-allocation-preflight-attempt.txt и allocation-restarted-pods.json. Следующий шаг — безопасно восстановить новую cohort/recovery binding, затем actualpreflight и sealed configs/probes.

RESULT фаза7 CPU2M: Job UIDe785a125-4502-4a77-a2de-cf5df59fdf39 terminalFailed2026-10-29T10:47:19Z, BaselineRejected/exit3/restarts0. Observer43415 завершён0; старый testhandle3101 отсутствовал и не создал лог, повтор92812 завершён0. Никаких живых handles/нагрузок этой серии нет. 3attempts/3observations/0failed_trials:200/400accepted,800slo_rejected completion31931/48000=66.5229%, dropped16069, p9592.962ms, CPUmean1.927553cores, max throttle1. Все raw/export/replay/frozen-prefix/Prometheus/actual-target проверки PASS. Это реальный CPU pressure calibration, не algorithm comparison.

Исходные данные: docs/evidence/phase-7-cpu-pilot,12files23565197bytes/gzip2990279bytes. Подтверждены31000warmup+46500measured successes, fixed2JVMcohort/actual12851250010005121024,13/13fresh steps/kernelOOMdelta0/restarts0. На400RPS CPUmean0.79667986cores=39.83399%limit2; throttle0 в сохранённых samples. В первом окне GC counters подтверждённо0: Measurement convention0 не является оценённым percentile0ms; график не рисует эту точку.

CPU preparation (plan/probes/frozenZIP/config/start metadata) и outcomes/auditor/figure/note57–58 сохранены в commitbc7645a. Никаких измерительных/optimizer source edits819e не было. STATE сокращён до актуальных указаний; полная прежняя история сохранена и её byte identity проверена перед заменой файла. CPU2M preparation выполнена: свежий actualpreflight,2API probes подтвердили2M/allocation0/retain0; hostfree38435119104bytes, guestPV1003473051648bytes отдельно. Plan/config/seal/manifest ZIP закреплён до Job; canonical42679400a3e1d2717a1dbc1fc6a92a4093207b3d791bfb62776faec300205360. Job создан один раз; preparation foundationPASS, commit0e905c1. Результаты сохранены в docs/evidence/phase-7-cpu2-pilot; observer закрыт.

## Completed

- CPU2M terminal outcome доказан: 10rawfiles41046695bytes/gzip5005066; 45330warmup+67931measured successes, scheduled140000/dropped26739. Fixed2JVMcohort/resources, coverage1/restarts0/OOM0. Независимый classifier/prefix auditor, terminal UID/creation-time binding, научный CSV/PNG/SVG/provenance/visualQA; note60 и thesis4.23.

- Программная основа: typed domain/SLO/objective, настоящий GP(RBF/Matérn)/EI/UCB/online ask-tell, direct static/random/PSO/BFO/hybrid с физическим budget/per-row WAL и replay; Java21 target, open-loop load generator, Prometheus collector, Service route/UID attribution.
- Реальная инфраструктура: kind3nodes, Helm, Prometheus/Grafana/OTLP, RBAC/QoS, in-place/rollout actuator, cooperative Lease, safe rollback/recovery. Проверены actual OOM, Prometheus outage, SIGTERM/hard crash. Это functional evidence, не полное сравнительное исследование.
- Direct functional traces static/random/PSO/BFO/hybrid: actual raw/replay/kernel/route и независимые PSO/BFO/hybrid equations. Hybrid resume сохранил byte-exact prefixes initial safety-stop. SmallB6/20RPS не доказывают superiority или поздние reproduction/dispersal стадии.
- Streaming export fa67138/ddf8542: readonly tokenless helper/shared nonblocking flock, exec binary stdout/receipt/CRC/strict paths/staged publish/APIUID cleanup. Проверены2real sessions,80MiB entropy transport (не JVM dataset), Linux5guards/API2guards. Legacy exporter сохранён.
- MIXED pilot b8765e9/b283251:155000successes, fixedcohort, independentPromarithmetics/sealedplan/CSV/scientificPNG/SVG, no causal/algorithm advantage claim. Request-only B97@800 projection~2.27GB отдельно от измеренного размера.
- CPU1M pilot verified и committedbc7645a:77500successes, sealedworkload/header audit, actualfinalkernel, zero-GC-vs-missingdata tests, CSV/PNG/SVG/provenance/QA. Не считать сравнение алгоритмов выполненным.

Точные исторические commit IDs, Job UIDs и ограничения прежних этапов находятся в архиве STATE и docs/evidence. Старые BO sessions имеют другой frozen image/source; их нельзя возобновлять новым runtime или при отличной durable safe configuration без корректного восстановления.

## Test Status

- Historical extraction: actual API60responses archived; source-byte/schema/attribution recipe + foundation 5 tests PASS / 0.085s (phase-7-historical-telemetry-tests.txt). This proves transport/preservation, not yet age/counter numerical validity. Instrumentation snapshot/source hashes stored in phase-7-instrumentation/availability.json. Diagnostic commit00f7a39, statistics commit26c6f9c.

- Diagnostics: 5 tests PASS / 5.661s (phase-7-warmup-diagnostics-tests.txt); foundation 3 PASS / 0.496s; strict diagnostics 0 errors/0 warnings. Проверены реальные 10 runs, scheduled boundary, error/drop accounting, decomposition, missing summary, duplicate/missing/off-grid metrics, throttle range и frozen 30s rate window. Полный suite после этого отдельного analysis module не повторялся: измерительный source не менялся, профильные проверки покрывают новую логику.

- После сбора: full unit 256 PASS / 13.819s (phase-7-warmup-postcollection-unit.txt). После добавления статистики: full unit 264 PASS / 26.617s (phase-7-warmup-analysis-full-unit.txt). Затем добавлена sensitivity check знаменателя; финальные 12 профильных проверок и foundation PASS / 6.731s (phase-7-warmup-statistics-tests.txt); strict analysis — phase-7-warmup-statistics-types.txt. Сырые данные, frozen scripts и runtime не менялись.

- Cohort refresh: real operator apply/accept дваPASS, оба hash-chain journals/newUID/restartOOM0/finalactualpreflight independentlyPASS (phase-7-cohort-refresh-proof.json). Production source не менялся; новый unit regression не нужен для этих operator действий.

- Последний полный unit run:215PASS17.915s (phase-7-cpu2-results-unit-suite.txt). После усиления terminal UID/time binding targeted4PASS0.432s, strict0errors; figure strict0errors; foundationPASS0errors.
- TargetedCPU4+MIXED4 auditor checks:8PASS0.297s, real records и повреждённые копии; source не изменяется.
- Strict Pyright: расширенный verify_pressure_pilot/audit_prometheus_window0errors; оба renderer через pyright-analysis.json0errors.
- Реальные CPU genericraw/count/quantile/kernel/route/hash-chain/model/ledger audit и API/JVM/kernel finalstatePASS; frozenplan/header/PromarithmeticsPASS.
- CPU scientificPNG/SVG visuallychecked: читаемые4панели, units/scales/no clipping, no-GC point absent, no inventedCI; hashes/source unchanged. Аналитические dependencies изолированы от engine NumPy2.3.5.
- Последний foundation после docs/консолидации —PASS0errors,60notes; stageddiffcheckPASS передbc7645a.
- Новый полный core HTTP regression в этом шаге не запускался. История прежнего intermittent temporal-bracket failure сохранена; root cause не объявлен исправленным, границы/quality guards не ослаблять.

## Obsidian Sync

Добавлена note78_Историческая_телеметрия_JIT_и_GC, note77/MOC дополнены: текущая observability против исторических данных, 60 post-hoc responses, lookback age, counters и явный pending numerical audit. Статус исходного анализа и правило прогрева не менялись.

Добавлена note77_Временные_окна_CPU_и_throttling, MOC/thesis4.33/refs синхронизированы: компоненты клиентской задержки, неаддитивность quantiles, overlapping rate windows и пределы причинных выводов. Linux kernel primary sources проверены 2026-10-31.

Добавлена note76_Статистика_прогрева_и_отказ_выбора: run-level SD/CV, парные log-интервалы, scheduled-time halves, SLO-rejected inclusion, отказ reference gate и раскрытие неоднозначности знаменателя. Note75/MOC/README/thesis4.32 синхронизированы. Старые записи ниже описывают исторические checkpoints.

76Markdown notes. Note74_Первый_опыт_единого_исполнителя добавлена. Note73_Единый_исполнитель_и_execution_seal добавлена. Note72_Инициализация_JVM_и_граница_трафика добавлена. Note71_Журнал_исполнителя_и_порядок_API добавлена. Note70_Job_identity_и_возобновление_наблюдения добавлена. Note69_Подготовка_30_конфигураций_прогрева добавлена; note68 помеченаsuperseded revision1. Note68_Блоки_прогрев_и_единица_повтора добавлена. Note67_Научный_график_allocation_серии добавлена. Note66_Проверяемая_таблица_allocation_и_формулы добавлена. Note65_Allocation_серия_частота_GC_и_percentile добавлена с actual итого, MOC синхронизирован. Note64_Аудит_калибровки_и_порядок_сессий добавлена. Note63_Фиксация_allocation_кампаний добавлена; MOC синхронизирован. Note62_Новая_cohort_штатным_rollout добавлена с actual recovery evidence; MOC синхронизирован. Note61_Аллокации_GC_и_номинальная_интенсивность добавлена, MOC/research protocol синхронизированы; foundationPASS0errors. Note60_CPU2M_насыщение_и_completion добавлена; note59 закрыта, MOC/README/thesis4.23 синхронизированы. Note59_CPU2M_калибровка_и_исходы добавлена с outcome semantics и подтверждённой подготовкой; MOC/README/thesis4.22 синхронизированы. CPU notes57_CPU_профиль_и_новая_лестница (startup и подтверждённые parameters) и58_CPU_результаты_и_нулевые_GC_события (actual results/zero-events interpretation) committedbc7645a. Note57 statuscompleted; MOC/README/thesis4.20–4.21 и research protocol draft синхронизированы/foundationPASS. Полный построчный walkthrough/defense prep ещё не закончен.

## Next Immediate Action

1. Все 30 slots завершены; старые handles/Jobs не возобновлять. Statistics committed26c6f9c, diagnostics committed00f7a39; portability304/22 source blobs PASS. Не объявлять 160s достаточным прогревом. Нет запущенных измерительных процессов этого шага.
2. START независимый численный аудит docs/evidence/phase-7-historical-telemetry/receipt.json: проверить все response SHA/source identities, timestamp grid, age/freshness, stable process_start, counter monotonicity/resets, missing GC series без нулевых подстановок. Затем описательно сопоставить compilation/GC increments с временными HTTP bins; не заявлять причинность. Новые файлы только analysis/, frozen scripts/runtime/protocol не менять. Receipt пока CAPTURED_NOT_YET_AUDITED. Пост-hoc archive отделён от исходного sealed dataset. До новых live измерений нужны гипотезы/предварительный протокол и свежая cohort.
3. Добавить в related work первоисточники Kruize JDConf2022 / Cereda PhD2022–2023 / смежные магистерские NCI2024 и Oulu2025, различая прямой аналог, смежную задачу и непроверенную новизну. Полный текст Oulu restricted: не приписывать ему прочитанные методы или результаты.
4. После диагностики зафиксировать новый протокол ДО любых новых данных. Порог 5% не менять по результату; новые длительности не запускать без обоснования. Для основной кампании всё ещё нужны бюджетно равные static/random/PSO/BFO/BO/hybrid/VPA сравнения, JVM/resource/joint ablations, drift, validation, CI/variance planning, архивирование/rehydration/capacity gate, scientific plots/CSV/XLSX, thesis00–06, defense/line walkthrough, DOCX/PDF visual QA, clean launch и R01–R18 completion audit.
5. Не удалять исходные результаты и не трогать unrelated lab_energy/. Полная цель активна.

## Runtime и команды

- Workspace: C:/Users/User/Documents/ChatGPT/Дипломная 2. UTF8 PowerShell/Python и кавычки обязательны.
- Python: C:/Users/User/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe. Engine PYTHONPATH=.tools/python;src/optimizer-engine;src/load-generator;tests/unit. OPENBLAS_NUM_THREADS=1, PYTHONUTF8=1.
- Analysis: .tools/analysis, Matplotlib3.11.2/NumPy2.5.4 отдельно; artifacts/figures/*/requirements.lock. Engine NumPy остаётся2.3.5, Linux runtime pinned.
- Kube ONLY: --kubeconfig artifacts/runtime/kubeconfig-kind.yaml --context kind-jvm-opt, namespacejvm-opt, Deploymentjvm-platform-target. После рестарта Docker saved profile не доказывает readiness; проверять actualAPI/JVM/kernel.
- SourceSHA819e2b06d08eb592ee7f860b259a3760f9f18e99e18947400a139a4cecba426b.
- Pinned image docker.io/library/jvm-opt-optimizer@sha256:07b03d4f1f43ea3499c2882930173535636eb51cf85baad3f73cff8f7b109586.
- Runtime provenance: docs/evidence/phase-7-direct-runner-import.json и phase-7-direct-runner-image-check.json. Streaming: scripts/export_optimizer_stream.py --session NAME --output NEWdirectory --provenance ...import.json. После export обязателен generic verifier с этим image-check.
- Defaultactualsafe128/512MiB heap,500/1000mCPU,512/1024MiB RAM на Pod; читать actual перед новым run. VPAOff при optimizerwriter. Три kind nodes разделяют одну12CPU/7.4GiB DockerVM, не независимые физические машины.
- Текущий режим доступа unrestricted/approval never (2026-10-31): sandbox_permissions в tool calls не передавать. Localgit branchcodex/jvm-online-optimization; commit identity только command-local Codex/codex@localhost, gc.auto=0 во время экспериментов. Глобальные config/ACL не менять.

## Обязательства до завершения всей цели

Полная исходная цель сохраняется: законченная Java21/onlineBO+GP+hybrid система, loadgen, Kubernetes/Prometheus/Grafana/OTLP, QoS/RBAC/VPA/in-place, WAL/Lease/recovery/safety, meaningful tests, воспроизводимые controlled comparisons и весь академический/учебный пакет.

Осталось: независимое уточнение CPUpressure threshold; allocation/GC/warmup и independent fixed-rate repeats/variance; protocol freeze/equalbudgets/seeds/initializationcontrols; direct+BO+VPA comparisons; JVM-only/resources-only/joint ablations; stationary/nonstationary/drift; independentvalidation/CI/effect sizes/sensitivity; scientificCSV/XLSX/figures; итоговые главы00–06/заключение/проверенные первоисточники; полный line walkthrough/defense; DOCX/PDF export с визуальнойQA; clean-environment launch/fullregression и требование-по-требованию R01–R18 audit.

Storage до main: CPU request-only projectionB97@800~2.29GB против PVCrequest1GiB; request не доказанная physical quota. Нужны actualPV/host capacity, verified compressed archives/rehydration/retention без удаления единственной копии данных. Нельзя подменять research outcomes маленькими functional traces или transport corpus. Превосходство алгоритма не доказано. Goalcomplete только после всех исходных требований и проверок.
