param([switch]$Offline)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$projectRoot = Split-Path -Parent "$PSScriptRoot"
$wheelDirectory = Join-Path "$projectRoot" '.tools/optimizer-wheels'
$lockFile = Join-Path "$projectRoot" 'infra/optimizer/requirements-linux-amd64.txt'
New-Item -ItemType Directory -Force -Path "$wheelDirectory" | Out-Null
$indexArguments = if ($Offline) { @('--no-index', '--find-links=/wheels') } else { @('--index-url', 'https://pypi.org/simple') }
& docker run --rm --platform linux/amd64 --read-only --tmpfs /tmp:rw,nosuid,nodev,size=128m `
    --mount "type=bind,source=$wheelDirectory,target=/wheels" `
    --mount "type=bind,source=$lockFile,target=/requirements.txt,readonly" `
    'python:3.12.14-slim-bookworm@sha256:1aaa65a85fda306ffb8b910824d4e93bdce61e212c7e87168123ea3073b41a1a' `
    python -m pip download --no-cache-dir --disable-pip-version-check --require-hashes --only-binary=:all: `
    @indexArguments --dest /wheels -r /requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Wheel download failed with exit $LASTEXITCODE; original lock is unchanged" }
