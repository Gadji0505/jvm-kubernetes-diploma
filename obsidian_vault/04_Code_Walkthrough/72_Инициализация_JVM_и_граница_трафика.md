---
tags: [kubernetes, recovery, jvm, experiments, code]
aliases: [Связь production rollout и начала трафика]
status: initializer-adapter-report-contracts-tested-no-new-rollouts
created: 2026-10-30
---

# Инициализация JVM и временная граница трафика

Связи: [[71_Журнал_исполнителя_и_порядок_API]], [[70_Job_identity_и_возобновление_наблюдения]], [[62_Новая_cohort_штатным_rollout]].

`warmup_initialization.initialize` соединяетpreparedslot/hostledger ссуществующимиproductionhelpers: prepare_direct_functional → initialize_research_baseline(Xms192) →actualpreflight → initialize_research_baseline(Xms128) →finalactualpreflight. Оба изменения проходятKubernetesLease/RolloutActuator/recover/accept; adapterнеpatchитDeploymentсам,неудаляетintent,неподаётнагрузкуинеcreatesJob.

> [!code]
> Entryпроверяетактивнуюinitialization_requestedphase,ordinal/session/archivebinding,workspacepath. Configfilesпишутсяexclusiveиfsync,существующиеbytesдолжнысовпасть. Всеoperatorjournals/reports/logs имеютотдельныеимена; reportFAILилиjournalбезreportостанавливаютadapterдляexplicitrecovery,анезапускаютapplyвторойраз. Helperвызываетсяargvlistбезshell,штатнымPython/PYTHONPATH/UTF8,егоstdout/stderrсохраняютсявновыйlog. Нетвнешнеготаймера,которыйубиваетrollback: productionactorимеетсобственныеAPI/rollouttimeouts; toolobserverможетyieldиожидатьтотжепроцесс.

`verify_reports` читаетобаoperatorreportsихhash-chainedJournal,сверяетterminalresearch_baseline_ready.actualсreport.after,actualheap/resources/restartOOM0,новыеPodUIDипоследовательность192after==128before. Finalpreflightдолженподтвердитьтотжедеплоймент,конфигурациюиPod/container/JVMcohort. Startingoldcohortможетиметьисторическийrestartcount,ноfreshafterобязателенчистый; текущийadapterпервымделомиспользуетстрогийpreflight. Старыйrestartнеобнуляетсявистории.

Послеvalidationсоздаётсяinitialization-proof.json сSHAобоихreports/journals/finalpreflight. Егоhash,cohortиcompleted_at идутвledger.initialization_ready. Callerдолжендоэтихдействийпроверитьexecutionseal,remainingorder,space2GiB иterminalwriters/VPA; adapterнеявляетсявсемcampaignexecutor.

> [!theory]
> Lagопределёнкакwarmup.started_at−completed_atпоследнегоaccepted128MiBsnapshot. Протоколдопускает0..60sвключительно. Передcreateпроверяетсятекущеевремя; послепрогонабудущийspecializedauditпроверитфактическийwarmupstart. Предварительнаяпроверканегарантирует,чтоPodJobбыстрозапустился. Приnegative/NaN/Inf/большем60lagнельзяназватьtreatmentвыполненнымпопротоколу; егоrawданныесохраняютсядлядиагностики.

5testsPASS0.089s используютactualзавершённые192/128operatorreports/journals: chainedcohort/proof,подменённыйreportотвергается,другаяfinalcohortотвергается,lagboundariesиnonfinite,existingfileнеперезаписывается. APIrolloutsне выполнялисьповторнодляэтихtests; этоverifier/adaptercontractcoverage,непроверкаactualnewfirstslotwarmup. Strict0errors; fullsuiteпроверенотдельно.

```mermaid
sequenceDiagram
    participant E as Executor + locked host Journal
    participant A as Initialization adapter
    participant H as Production helpers + Lease
    E->>A: Bound slot, initialization_requested
    A->>H: actualpreflight + apply192 + accept
    A->>H: actualpreflight + apply128 + accept
    A->>H: finalactualpreflight
    A->>A: journals/reports/cohort/hash/lag
    A->>E: proof SHA + cohort + completed_at
    E->>E: fsync initialization_ready
```

> [!exam]
> Почемубезпредварительногопрогреваworkloadprobes? ОнидобавилибынеучтённыйтрафикмеждуfreshJVMиwarmup. Параметрыужепроверенывpilot; readiness/metricsзапросыостаютсяидокументируются. 160sвпланенеобъявленыsteady-stateфактомдоизмерений.

Далее: actualexecutionseal,checkedCM/Jobcreate/WALreceipts,sameUIDwait/export иinitialization/lag/order/outcomeaudit. Все30warmupexperimentsпокаещёне запускались. Нельзяподменятьend-to-endдоказательствоуспешнымразборомстарыхreports.
