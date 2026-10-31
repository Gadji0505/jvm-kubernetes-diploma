# Исполнение конечной CPU follow-up серии

Driver выполняет20calibration runs из `cpu-followup-protocol.md`. Он не заменяет main comparisons/ablations/drift/validation и не выбирает universal warmup автоматически. Immutable bundle сохраняет исторический статус PREPARED_NOT_EXECUTION_READY; новый execution seal и текущие gates отдельно разрешают исполнение. Код и unit tests не являются результатом live серии.

## Команды

PowerShell из корня проекта, подтверждённый Docker/kind-jvm-opt и pinned images. Во время measured Job никаких сборок/тестов.

```powershell
[Console]::OutputEncoding=[System.Text.Encoding]::UTF8
$env:PYTHONUTF8='1'
$env:OPENBLAS_NUM_THREADS='1'
$env:PYTHONPATH='.tools/python;src/optimizer-engine;src/load-generator'
$studyPython='C:/Users/User/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
& $studyPython -m analysis.execute_study seal --bundle 'docs/evidence/phase-7-cpu-followup-prepared.zip' --seal 'docs/evidence/phase-7-cpu-followup-execution-seal.json'
& $studyPython -m analysis.execute_study run --bundle 'docs/evidence/phase-7-cpu-followup-prepared.zip' --seal 'docs/evidence/phase-7-cpu-followup-execution-seal.json' --state-dir 'docs/evidence/phase-7-cpu-followup' --docker-storage "$env:LOCALAPPDATA/Docker/wsl/disk/docker_data.vhdx" --observe-seconds 1200
```

Seal создаётся новым файлом до study Jobs/ConfigMaps; проверяются20slots, отсутствие активных Jobs, actual runner digest на трёх nodes и archive prerequisite. Связаны все Python sources analysis/scripts/engine/loadgen, installed runtime bytes/versions, pinned provenance и исходные артефакты. Unit envelopes из scratch directory не являются live seals.

Run удерживает host Journal lock. Для нового slot проверяются completed proof chains/raw sources/telemetry/archives, прежняя когорта, новый capacity snapshot и192→128 initialization. Первый expected baseline1000m из исходной policy; далее — previous serialized treatment. ConfigMap/Job single-create используют fsynced intent/attempt/UID receipt.

LIVE_SAME_UID_RESUME означает, что Job жив: следующий вызов наблюдает тот же UID. Новый эксперимент не создаётся; timeout наблюдения не равен failure. Default1200s покрывает плановый640+120s, actual scheduling и initialization lag всё равно проверяются.

После terminal: raw/journal/runtime/kernel/actual checks, frozen window/cohort/lag/outcome, prospective telemetry, archive/rehydration и только затем whole-proof SHA/slot_audited. Valid SLO rejection сохраняется как наблюдение; infrastructure/quality/safety failure останавливает кампанию. Исходные данные сохраняются; избыточная rehydrated copy восстанавливается из retained gzip.

После SLOT_AUDITED тот же run command начинает следующий serialized slot. После20slots возвращается ALL20_AUDITED_RESEARCH_GOAL_STILL_INCOMPLETE: численный анализ и основные исследования диплома остаются обязательными.

## Прерывание

Существующие initial reports/journals не переигрываются. После initializer/export/telemetry/archive faults нужны явная диагностика и evidence-backed remediation. Не удалять WAL, не подставлять другой session/UID и не заменять failed/missing trial успешным повтором.

Режим reconcile читает actual ConfigMap/Job для uncertain create/observation faults, проверяет UID/spec и сохраняет remediation proof без API write. Он не принимает initializer faults. После него run продолжает существующую lifecycle, не повторяет create.
