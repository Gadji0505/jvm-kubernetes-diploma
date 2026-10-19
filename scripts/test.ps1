param(
    [string]$PythonExecutable = 'python',
    [switch]$TypeCheck
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$projectRoot = Split-Path -Parent "$PSScriptRoot"
$localPackages = Join-Path "$projectRoot" '.tools/python'
if (Test-Path -LiteralPath "$localPackages") {
    $env:PYTHONPATH = "$localPackages;$env:PYTHONPATH"
}
Push-Location -LiteralPath "$projectRoot"
try {
    & "$PythonExecutable" -m unittest discover -s 'tests/unit' -v
    if ($LASTEXITCODE -ne 0) { throw "Unit tests failed with exit $LASTEXITCODE" }
    & "$PythonExecutable" -m unittest discover -s 'tests/integration' -v
    if ($LASTEXITCODE -ne 0) { throw "Integration tests failed with exit $LASTEXITCODE" }
    if ($TypeCheck) {
        & npx.cmd --cache '.tools/npm-cache' --yes --package 'pyright@1.1.407' pyright --pythonpath "$PythonExecutable" --project 'pyproject.toml'
        if ($LASTEXITCODE -ne 0) { throw "Type check failed with exit $LASTEXITCODE" }
    }
} finally {
    Pop-Location
}
