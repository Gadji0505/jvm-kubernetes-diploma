param()
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
. "$PSScriptRoot/helm_environment.ps1"
$projectRoot = Split-Path -Parent "$PSScriptRoot"
$helm = Join-Path "$projectRoot" '.tools/bin/helm.exe'
$kubeconfigPath = Join-Path "$projectRoot" 'artifacts/runtime/kubeconfig-kind.yaml'
$lock = Get-Content -LiteralPath (Join-Path "$projectRoot" 'infra/monitoring/chart.lock.json') -Raw | ConvertFrom-Json
$values = Join-Path "$projectRoot" 'infra/monitoring/values.yaml'
& kubectl --kubeconfig "$kubeconfigPath" --context 'kind-jvm-opt' apply -f (Join-Path "$projectRoot" 'infra/monitoring/namespace.yaml')
if ($LASTEXITCODE -ne 0) { throw 'Cannot prepare the isolated monitoring namespace' }
& "$helm" upgrade --install 'jvm-monitoring' 'research-prometheus/kube-prometheus-stack' --version "$($lock.version)" --namespace 'monitoring' --kubeconfig "$kubeconfigPath" --kube-context 'kind-jvm-opt' --values "$values" --wait --timeout '12m'
if ($LASTEXITCODE -ne 0) { throw 'Monitoring install failed; inspect retained resources before retrying' }
& kubectl --kubeconfig "$kubeconfigPath" --context 'kind-jvm-opt' get pods -n 'monitoring' -o wide
if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect monitoring pods' }
