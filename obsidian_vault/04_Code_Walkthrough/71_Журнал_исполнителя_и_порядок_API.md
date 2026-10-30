---
tags: [recovery, journal, experiments, code]
aliases: [Почему attempt записывается до API]
status: durable-metadata-ledger-tested-no-experiment-launches
created: 2026-10-30
---

# Журнал исполнителя и порядок API

Связи: [[70_Job_identity_и_возобновление_наблюдения]], [[69_Подготовка_30_конфигураций_прогрева]], [[62_Новая_cohort_штатным_rollout]].

`warmup_execution_ledger.ExecutionLedger` хранитhostorchestrationstatesповерхсуществующегоproductionJournal: filelock,hashchain,flush/fsync иreplay. BindingтребуетSHAarchive/protocol/controller/runtime/executionsealи30уникальныхserializedsessions. Приоткрытииизменённыйbindingилиscheduleнеусыновляетстаруюисторию. LedgerневычисляетJ,неподменяетrawmeasurements иневыполняетAPIwrites.

> [!code]
> recordсначалапроверяетeventчерез_apply, затемJournal.appendделаетfsync,послечегообновляетсяin-memorystate. CallerможетвызыватьAPIcreateтолькопослеуспешногоrecordattempt. Еслипроцессзавершитсяпослеappend,но доmemoryassignment, reopenвосстановитattemptизhashchain. DuplicateattemptзапрещёндажееслиAPIreceiptещёнет.

```mermaid
flowchart TD
    A[Initialization requested] --> B[Ready: proof SHA + fresh cohort + time]
    B --> C[ConfigMap intent]
    C --> D[ConfigMap attempt fsync]
    D --> E[ConfigMap UID receipt]
    E --> F[Job intent]
    F --> G[Job attempt fsync]
    G --> H[Job UID receipt]
    H --> I[Terminal condition + evidence SHA]
    I --> J[Audited + safe continuation decision]
    J --> K[Следующий serialized slot]
```

Переходыстрогопоследовательны. beginдопускаеттолькоordinal=len(states)+1/sessionизschedule. Следующийslotневозможенбезslot_audited/safe_to_continueTrue. Инициализациясодержит2тройкиPodUID/containerID/JVMrunID; дублиPodUID иповторUIDизлюбогораннегослотаотвергаются. Сохраняетсяcompleted_atдлябудущегоlagcheck, но самlag0..60проверитexecutor/auditor, анеэтотledger.

Faultнепозволяетпродолжитьlifecycleдоexplicitremediationсreason/proofSHA. Remediationснимаеттолькоfaultflag,неотменяетattempt,нередактируетисторию,неразрешаетповторAPI. Повторнаяreceiptможетприйтитолькопослереальногоreconcileтого жеJobUID. Значениеsafe_to_continueневычисляетсяledger: futureindependentauditorобязанпроверитьquality/safety/SLO/protocolиreporthash.

> [!theory]
> Записьintentозначаетнамерение,attemptозначаетвозможностьсовершившегосяпобочногоэффекта,receiptподтверждаетidentity. ПотеряответаAPIнеотменяетattempt. ПоэтомупослеreopenнельзясчитатьпропущенныйreceiptразрешениемсоздатьновыйJob. Hashchainпоказываетизмененияистории,нонеявляетсяцифровойподписьюи незаменяетactualAPIverification.

5testsPASS0.174s: close/reopenпослеattempt,exactbyteprefixсохраняетсяпоследальнейшихevents; bindingmismatchнеизменяетфайл; skippedstage/unsafeadvanceотвергаются; fault/remediation; cohortreuse. Initializationmetadataберётсяизсохранённогоactualoperatorreport, аunitUIDreceiptsявнослужебные. Этоmetadata-state тесты,неactualwarmuplaunches,неperformanceevidenceинеиспытаниепотериэлектропитания. Strict0errors; полныйsuiteпроверенотдельно.

> [!exam]
> Зачемдваждыпроверять — ledgerиactualJob? Ledgerзнает,чтоexecutorуспелзаписать, Kubernetesзнает,что реальносуществует. Толькоихсопоставлениесbundle/UIDиаудитомпозволяетбезопасновозобновитьнаблюдение.

Следующийэтап: интеграцияactualproductioninitializer/Lease/recovery,space2GiB,freshUID/lag,preexecutionseal,createonce/watch/export/audit. Ledgerсампоcебенеозначаетготовность30runexecutor. НовыхwarmupJobsпо-прежнемунет.
