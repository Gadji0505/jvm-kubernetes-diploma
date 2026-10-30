---
tags: [kubernetes, recovery, experiments, code]
aliases: [Intent attempt и UID receipt Job]
status: bundle-reconciliation-tests-api-inspection-verified
created: 2026-10-30
---

# Job identity и возобновление наблюдения

Связи: [[69_Подготовка_30_конфигураций_прогрева]], [[64_Аудит_калибровки_и_порядок_сессий]], [[52_Обслуживание_и_завершённый_rollout_intent]].

`warmup_job_control.slot` читаетpreparedZIP целиком: ровно63flatentries/no duplicates, declaredrawsize<=10MiB,62SHA иpinnedimage. Все30rowsсопоставляютсяserializedschedule-v2; policyсноваreconstructedproductionfactory иcanonicalbytes сравниваются. Все30manifests сравниваютсясproductionrender, анепростоимяфайла. Возвращаетсявыбранныйslot вместеarchiveSHA/config/ConfigMap/Job.

> [!code]
> reconcile(expected,actual,recorded_uid,create_intent,create_attempted) — чистая stateclassification безAPIwrites. ЕслиJobсуществует, проверяетnamespace/name/labels/UID,backoff/deadline,SA/automount/restartpolicy/security/nodeSelector/volumes,единственныйcontainerimage/args/resources/mounts/security,отсутствиеcommand/env/envFrom/init/ephemeralcontainers. Terminal толькоTrueComplete/Failed;active0илинаблюдательныйtimeoutнетерминальны. Противоречивыеterminalconditionsотвергаются.

Триразныхфакта: intentразрешаетконкретныйJob, attemptфиксируетпопыткуAPIcreate, receiptсодержитactualUID. ДоattemptиauthoritativeNotFound можноCREATE. ПослеattemptиNotFound — остановка, неавтоповтор: Jobмогсуществоватьи бытьудалён. ПослеUIDreceiptисчезнувшийJobтоже не пересоздаётся. ExistingJobбезintentнеусыновляется; unreceiptedJobможнопринятьтолькопридоказаннойattemptиexactspec. ЭтоещёнесамWALorchestrator: будущийdriverобязанзаписатьэтисобытиядолюбогоAPIwrite.

```mermaid
flowchart TD
    A[Read actual Job] --> B{API read succeeded?}
    B -->|нет| STOP[Остановка; не считать NotFound]
    B -->|да| C{Job существует?}
    C -->|нет, attempt/UID были| STOP
    C -->|нет, intent есть, attempt нет| NEW[Можно подготовить create]
    C -->|да| D[Проверка identity/spec/intents]
    D --> E{True Complete/Failed?}
    E -->|нет| OBS[Наблюдать тот же UID]
    E -->|да| END[Сохранить terminal и аудит]
```

`actual_job` вызываетkubectlget сignore-not-found; толькоуспешныйпустойответпревращаетсявNone. Transport/auth/timeouterrors helperвозвращаетexception. Read-onlyCLI наrealcluster подтвердилfirstwarmupJobотсутствует, не создаваяJob илиConfigMap. Evidence phase-7-warmup-first-inspection.json.

> [!theory]
> Kubernetes admission добавилвсохранённыйrealJobvolumeConfigMapdefaultMode420(0644). Проверкапозволяетудалитьтолькоэтотизвестныйdefaultпередсравнением, другойmodeотвергается. РеальныйkubectlcreateListreceiptсодержалнесколькоJSONobjectsподряд; testfixtureдекодируетпервыйConfigMapнеизменяяисходныйreceipt. Сначалаtestsвыявилиэтидваразличия, диагностическиелогисохранены.

TestsиспользуютнастоящиеallocationJob/ConfigMapreceipts+явноизменённыекопииstatus/UID/args/command/volumemode/configdata. НикакихsyntheticJVMmeasurementsнет.5targetedPASS0.185s доусиленияuncertaincreateguard, strict0errors; полныйsuiteповторёнпослеизменений. НеобъявлятьпровереннымиAPIcreate/resumeWALслучаи, покаdriverнеинтегрированиреальнопроверен.

> [!exam]
> ПочемуNotFoundпослеtimeoutнеразрешаетповторJob? NotFoundописываетнастоящее, анеисторию. Jobмогуспетьисполнитьсяи исчезнуть. DurableattemptиUIDreceiptнужныдляразличениясозданияинаблюдения; неопределённостьнеравнаразрешениюповторитьэксперимент.

Следующийшаг — orchestrationWAL, actualinitialization/Lease/recovery/space/lag иfinalseal; затемlaunch/watch/export/specializedaudit. Покареализованыvalidatedslotreader/reconciliation/readonlyinspection, анеполный30runexecutor. Новыхwarmupданныхнет.
