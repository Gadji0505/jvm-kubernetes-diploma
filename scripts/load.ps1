param(
    [Parameter(Mandatory = $true)][string]$Scenario,
    [Parameter(Mandatory = $true)][string]$RawLog,
    [string]$Url = 'http://127.0.0.1:8080',
    [string]$PythonExecutable = 'python',
    [int]$Concurrency = 32,
    [double]$Timeout = 5.0,
    [double]$MaxLag = 0.05,
    [int]$Seed = 17,
    [ValidateSet('deterministic', 'poisson')][string]$ArrivalProcess = 'deterministic'
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$projectRoot = Split-Path -Parent "$PSScriptRoot"
$env:PYTHONPATH = "$(Join-Path "$projectRoot" '.tools/python');$(Join-Path "$projectRoot" 'src/optimizer-engine');$(Join-Path "$projectRoot" 'src/load-generator');$env:PYTHONPATH"
& "$PythonExecutable" -m jvm_load --url "$Url" --scenario "$Scenario" --raw-log "$RawLog" --concurrency "$Concurrency" --timeout "$Timeout" --max-lag "$MaxLag" --seed "$Seed" --arrival-process "$ArrivalProcess"
if ($LASTEXITCODE -ne 0) { throw "Load generator failed with exit $LASTEXITCODE" }
