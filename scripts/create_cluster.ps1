param()
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$projectRoot = Split-Path -Parent "$PSScriptRoot"
$kindExecutable = Join-Path "$projectRoot" '.tools/bin/kind.exe'
$configuration = Join-Path "$projectRoot" 'infra/k8s/kind-config.yaml'
$kubeconfigPath = Join-Path "$projectRoot" 'artifacts/runtime/kubeconfig-kind.yaml'
if (-not (Test-Path -LiteralPath "$kindExecutable")) { throw 'Install and verify kind with scripts/install_cluster_tools.ps1 first' }
New-Item -ItemType Directory -Path (Split-Path -Parent "$kubeconfigPath") -Force | Out-Null
& docker info --format '{{.ServerVersion}}'
if ($LASTEXITCODE -ne 0) { throw 'Docker Engine is not available' }
$clusters = & "$kindExecutable" get clusters
if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect kind clusters' }
if (@($clusters) -contains 'jvm-opt') {
    if (-not (Test-Path -LiteralPath "$kubeconfigPath")) {
        throw 'Cluster jvm-opt already exists without this project kubeconfig; inspect ownership before reuse'
    }
    Write-Output 'Reusing the existing jvm-opt cluster with the project kubeconfig'
} else {
    if (Test-Path -LiteralPath "$kubeconfigPath") {
        throw 'A kubeconfig exists but the cluster is absent; preserve and inspect it before creating another cluster'
    }
    & "$kindExecutable" create cluster --name 'jvm-opt' --config "$configuration" --kubeconfig "$kubeconfigPath" --wait '180s' --retain
    if ($LASTEXITCODE -ne 0) { throw 'kind cluster creation failed; retained state must be inspected before retry' }
}
& kubectl --kubeconfig "$kubeconfigPath" --context 'kind-jvm-opt' wait --for=condition=Ready nodes --all --timeout=180s
if ($LASTEXITCODE -ne 0) { throw 'One or more Kubernetes nodes are not Ready' }
& "$PSScriptRoot/configure_kubelet_metrics.ps1"
& kubectl --kubeconfig "$kubeconfigPath" --context 'kind-jvm-opt' get nodes -o wide
if ($LASTEXITCODE -ne 0) { throw 'Cannot read cluster nodes' }
& kubectl --kubeconfig "$kubeconfigPath" --context 'kind-jvm-opt' version -o json
if ($LASTEXITCODE -ne 0) { throw 'Cannot verify Kubernetes versions' }
