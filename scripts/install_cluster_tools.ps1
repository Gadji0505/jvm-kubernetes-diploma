param(
    [string]$KindVersion = 'v0.33.0',
    [string]$HelmVersion = 'v3.22.1'
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$projectRoot = Split-Path -Parent "$PSScriptRoot"
$downloadRoot = Join-Path "$projectRoot" '.tools/downloads'
$binaryRoot = Join-Path "$projectRoot" '.tools/bin'
foreach ($directory in @($downloadRoot, $binaryRoot)) {
    New-Item -ItemType Directory -Path "$directory" -Force | Out-Null
}
foreach ($version in @($KindVersion, $HelmVersion)) {
    if ($version -notmatch '^v\d+\.\d+\.\d+$') { throw 'A pinned stable version is required' }
}

function Get-VerifiedDownload {
    param([string]$Url, [string]$HashUrl, [string]$Destination)
    $checksumFile = "$Destination.sha256"
    foreach ($request in @(@{Url=$Url; Path=$Destination}, @{Url=$HashUrl; Path=$checksumFile})) {
        if (Test-Path -LiteralPath "$($request.Path)") { continue }
        for ($attempt = 1; $attempt -le 3; $attempt++) {
            try {
                Invoke-WebRequest -Uri "$($request.Url)" -OutFile "$($request.Path)" -TimeoutSec 90
                break
            } catch {
                if ($attempt -eq 3) { throw }
                Start-Sleep -Seconds $attempt
            }
        }
    }
    $expected = ((Get-Content -LiteralPath "$checksumFile" -Raw).Trim() -split '\s+')[0].ToLowerInvariant()
    if ($expected -notmatch '^[a-f0-9]{64}$') { throw 'Published SHA-256 has an invalid format' }
    $actual = (Get-FileHash -LiteralPath "$Destination" -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) { throw "SHA-256 verification failed for $Destination; refusing execution" }
    return $actual
}

$kindUrl = "https://github.com/kubernetes-sigs/kind/releases/download/$KindVersion/kind-windows-amd64"
$kindDownload = Join-Path "$downloadRoot" "kind-$KindVersion.exe"
$kindHash = Get-VerifiedDownload -Url "$kindUrl" -HashUrl "$kindUrl.sha256sum" -Destination "$kindDownload"
$kindExecutable = Join-Path "$binaryRoot" 'kind.exe'
Copy-Item -LiteralPath "$kindDownload" -Destination "$kindExecutable" -Force
$kindOutput = & "$kindExecutable" version
if ($LASTEXITCODE -ne 0 -or "$kindOutput" -notlike "kind $KindVersion*") { throw 'kind executable version verification failed' }

$helmUrl = "https://get.helm.sh/helm-$HelmVersion-windows-amd64.zip"
$helmDownload = Join-Path "$downloadRoot" "helm-$HelmVersion.zip"
$helmHash = Get-VerifiedDownload -Url "$helmUrl" -HashUrl "$helmUrl.sha256sum" -Destination "$helmDownload"
$helmStaging = Join-Path "$downloadRoot" "helm-$HelmVersion-unpacked"
Expand-Archive -LiteralPath "$helmDownload" -DestinationPath "$helmStaging" -Force
$helmExecutable = Join-Path "$binaryRoot" 'helm.exe'
Copy-Item -LiteralPath (Join-Path "$helmStaging" 'windows-amd64/helm.exe') -Destination "$helmExecutable" -Force
$helmOutput = & "$helmExecutable" version --short
if ($LASTEXITCODE -ne 0 -or "$helmOutput" -notlike "$HelmVersion*") { throw 'Helm executable version verification failed' }

$manifest = [ordered]@{
    schema = 1
    platform = 'windows-amd64'
    kind = [ordered]@{version=$KindVersion; url=$kindUrl; sha256=$kindHash; verified_version="$kindOutput"}
    helm = [ordered]@{version=$HelmVersion; url=$helmUrl; archive_sha256=$helmHash;
        executable_sha256=(Get-FileHash -LiteralPath "$helmExecutable" -Algorithm SHA256).Hash.ToLowerInvariant(); verified_version="$helmOutput"}
}
$manifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path "$projectRoot" 'infra/toolchain.lock.json') -Encoding utf8
$manifest | ConvertTo-Json -Depth 5
