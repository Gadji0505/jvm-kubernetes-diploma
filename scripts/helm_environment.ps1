[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$clusterProjectRoot = Split-Path -Parent "$PSScriptRoot"
$env:HELM_CONFIG_HOME = Join-Path "$clusterProjectRoot" '.tools/helm/config'
$env:HELM_CACHE_HOME = Join-Path "$clusterProjectRoot" '.tools/helm/cache'
$env:HELM_DATA_HOME = Join-Path "$clusterProjectRoot" '.tools/helm/data'
foreach ($directory in @($env:HELM_CONFIG_HOME, $env:HELM_CACHE_HOME, $env:HELM_DATA_HOME)) {
    New-Item -ItemType Directory -Path "$directory" -Force | Out-Null
}
