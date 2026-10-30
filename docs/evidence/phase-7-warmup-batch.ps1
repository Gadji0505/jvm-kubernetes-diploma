[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Resolve-Path -LiteralPath "$PSScriptRoot/../..").Path
$env:PYTHONUTF8 = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:PYTHONPATH = '.tools/python;src/optimizer-engine;src/load-generator;tests/unit'
$taskPython = 'C:/Users/User/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
for ($expectedOrdinal = 2; $expectedOrdinal -le 30; $expectedOrdinal++) {
    $last = Get-Content -LiteralPath 'docs/evidence/phase-7-warmup-v2/execution.jsonl' -Tail 1 -Encoding UTF8 | ConvertFrom-Json
    if ($last.event.kind -ne 'slot_audited' -or $last.event.ordinal -ne ($expectedOrdinal - 1) -or $last.event.payload.safe_to_continue -ne $true) {
        throw 'Unexpected predecessor; inspect same executor/UID before any further run'
    }
    Write-Output "BATCH_START ordinal=$expectedOrdinal"
    & $taskPython scripts/execute_warmup.py run --bundle docs/evidence/phase-7-warmup-prepared-v2.zip --seal docs/evidence/phase-7-warmup-execution-seal.json --state-dir docs/evidence/phase-7-warmup-v2 --observe-seconds 300 | Tee-Object -Append -FilePath 'docs/evidence/phase-7-warmup-batch-output.txt'
    if ($LASTEXITCODE -ne 0) { throw 'Executor stopped; retain fault and all artifacts, do not repeat attempt' }
    $last = Get-Content -LiteralPath 'docs/evidence/phase-7-warmup-v2/execution.jsonl' -Tail 1 -Encoding UTF8 | ConvertFrom-Json
    if ($last.event.kind -ne 'slot_audited' -or $last.event.ordinal -ne $expectedOrdinal -or $last.event.payload.safe_to_continue -ne $true) {
        Write-Output 'BATCH_OBSERVATION_BOUND: inspect SAME live UID; no successor created'
        exit 2
    }
    $env:WARMUP_BATCH_ORDINAL = [string]$expectedOrdinal
    @'
from pathlib import Path
import json, os, re
n=int(os.environ['WARMUP_BATCH_ORDINAL']); root=Path('docs/evidence/phase-7-warmup-v2')
rows=[]
for i in range(1,n+1):
    d=root/f'{i:02d}'; p=json.loads((d/'audit.json').read_bytes()); assert p['status']=='PASS'
    c=json.loads((d/'session/configuration.json').read_bytes()); traffic=c['execution']['traffic']; stage=traffic['stages'][0]
    e=next(json.loads(line)['event'] for line in (d/'session/operations.jsonl').read_bytes().splitlines() if json.loads(line)['event']['kind']=='controller_measurement')
    m=p['window']['metrics']; w=e['warmup']
    rows.append((i,stage['profile'],int(traffic['warmup_s']),p['window']['outcome']['category'],m['succeeded'],m['scheduled'],w['dropped'],m['latency_p95_ms'],p['actual_initialization_lag_s']))
status='collected-analysis-pending' if n==30 else 'collecting'
content=f'''---
tags: [experiments, warmup, jvm, defense]
aliases: [Фактические запуски проверки прогрева]
status: {status}
created: 2026-10-30
---

# Серия повторных опытов и прогрев

Связи: [[74_Первый_опыт_единого_исполнителя]], [[73_Единый_исполнитель_и_execution_seal]], [[69_Подготовка_30_конфигураций_прогрева]].

Проверены {n}/30 запланированных deployment-level runs. Каждый имеет новую JVM cohort, fixed workload, sealed config и собственные raw journals. Таблица содержит фактические результаты, а не заменяет будущий анализ вариативности и прогрева.

| Slot | Workload | Warmup s | Outcome | Measure successes / scheduled | Warmup dropped | HTTP p95 ms | Init lag s |
|---:|---|---:|---|---:|---:|---:|---:|
'''
for i,profile,warm,category,success,scheduled,dropped,p95,lag in rows:
    content+=f'|{i}|{profile}|{warm}|{category}|{success}/{scheduled}|{dropped}|{p95:.6f}|{lag:.6f}|\n'
content+='''
> [!code]
> Сценарий batch только вызывает неизменный sealed executor по одному slot, проверяет safe audited predecessor и сохраняет checkpoint между измерениями. Он не меняет source/config/protocol, не повторяет uncertain create и останавливается при fault или observation bound. Host tests/builds во время measurement не выполняются.

> [!theory]
> HTTP requests и два Pod внутри одного run не независимые статистические повторы. Warmup drops публикуются отдельно; measured SLO относится к следующему60s окну. Даже сбор всех30runs не доказывает преимущество оптимизатора: это exploratory warmup/variance study.

> [!exam]
> Почему продолжение разрешается по audited predecessor? Успешный Job сам по себе не доказывает качество телеметрии, правильный workload, новую cohort или допустимый lag. Все эти проверки делает executor до записи safe_to_continue.
'''
note=Path('obsidian_vault/04_Code_Walkthrough/75_Серия_повторных_опытов_и_прогрев.md'); note.write_text(content,encoding='utf-8',newline='\n')
moc=Path('obsidian_vault/00_MOC/00_Главная_Карта_Диплома.md'); text=moc.read_text(encoding='utf-8')
if '[[75_Серия_повторных_опытов_и_прогрев]]' not in text:
    moc.write_text(text+'\n- [[75_Серия_повторных_опытов_и_прогрев]] — фактическая таблица serialized warmup runs и условия safe continuation.\n',encoding='utf-8',newline='\n')
state=Path('STATE.md'); text=state.read_text(encoding='utf-8')
message=f'<!-- WARMUP_BATCH_START -->\nBatch collection: {n}/30 audited, last slot{n} safely completed. Сохранены raw/proofs/Obsidian; remaining{30-n}. Следующий slot разрешает только sealed executor. Основной goal не завершён.\n<!-- WARMUP_BATCH_END -->'
text=re.sub(r'<!-- WARMUP_BATCH_START -->.*?<!-- WARMUP_BATCH_END -->',lambda _:message,text,flags=re.S)
state.write_text(text,encoding='utf-8',newline='\n')
'@ | & $taskPython -
    if ($LASTEXITCODE -ne 0) { throw 'Documentation checkpoint failed; stop before successor' }
    git add STATE.md docs/evidence/phase-7-warmup-v2 docs/evidence/phase-7-warmup-batch.ps1 docs/evidence/phase-7-warmup-batch-output.txt 'obsidian_vault/00_MOC/00_Главная_Карта_Диплома.md' 'obsidian_vault/04_Code_Walkthrough/75_Серия_повторных_опытов_и_прогрев.md'
    if ($LASTEXITCODE -ne 0) { throw 'Git staging failed' }
    Get-ChildItem -LiteralPath 'docs/evidence/phase-7-warmup-v2' -Recurse -Filter '*.log' | ForEach-Object { git add -f -- $_.FullName; if ($LASTEXITCODE -ne 0) { throw 'Log staging failed' } }
    git diff --cached --check
    if ($LASTEXITCODE -ne 0) { throw 'Staged evidence check failed' }
    git -c user.name=Codex -c user.email=codex@localhost -c gc.auto=0 commit -m "Preserve audited warmup deployment run $expectedOrdinal and learning checkpoint"
    if ($LASTEXITCODE -ne 0) { throw 'Commit failed; stop before successor' }
    Write-Output "BATCH_CHECKPOINT ordinal=$expectedOrdinal"
}
Write-Output 'BATCH_DATA_COLLECTION_DONE:30audited; statistical analysis and full diploma goal remain'
