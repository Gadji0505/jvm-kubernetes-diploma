param()
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
. "$PSScriptRoot/helm_environment.ps1"
$projectRoot = Split-Path -Parent "$PSScriptRoot"
$helm = Join-Path "$projectRoot" '.tools/bin/helm.exe'
$kubeconfigPath = Join-Path "$projectRoot" 'artifacts/runtime/kubeconfig-kind.yaml'
$chart = Join-Path "$projectRoot" 'infra/k8s/charts/jvm-platform'
$rendered = Join-Path "$projectRoot" 'artifacts/runtime/target-rendered.yaml'
& "$helm" lint "$chart" --strict
if ($LASTEXITCODE -ne 0) { throw 'Target chart lint failed' }
& "$helm" template 'jvm-platform' "$chart" --namespace 'jvm-opt' | Set-Content -LiteralPath "$rendered" -Encoding utf8
if ($LASTEXITCODE -ne 0) { throw 'Target chart render failed' }
& kubectl --request-timeout=30s --kubeconfig "$kubeconfigPath" --context 'kind-jvm-opt' apply -f (Join-Path "$projectRoot" 'infra/k8s/namespace.yaml')
if ($LASTEXITCODE -ne 0) { throw 'Cannot create target namespace' }
& kubectl --request-timeout=30s --kubeconfig "$kubeconfigPath" --context 'kind-jvm-opt' apply --dry-run=server -f "$rendered" -n 'jvm-opt'
if ($LASTEXITCODE -ne 0) { throw 'Kubernetes server rejected the target manifests' }
& "$helm" upgrade --install 'jvm-platform' "$chart" --namespace 'jvm-opt' --kubeconfig "$kubeconfigPath" --kube-context 'kind-jvm-opt' --wait --timeout '180s'
if ($LASTEXITCODE -ne 0) { throw 'Target install failed; inspect retained resources before retrying' }
& kubectl --request-timeout=15s --kubeconfig "$kubeconfigPath" --context 'kind-jvm-opt' get pods -n 'jvm-opt' -o wide
if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect target readiness' }
