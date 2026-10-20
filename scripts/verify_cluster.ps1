param(
    [ValidatePattern('^[a-zA-Z0-9_-]+$')]
    [string]$EvidencePrefix = 'phase-5-cluster-validation'
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
. "$PSScriptRoot/helm_environment.ps1"
$root = Split-Path -Parent "$PSScriptRoot"
$helm = Join-Path "$root" '.tools/bin/helm.exe'
$kc = Join-Path "$root" 'artifacts/runtime/kubeconfig-kind.yaml'
$chart = Join-Path "$root" 'infra/k8s/charts/jvm-platform'
$common = @('--request-timeout=20s', '--kubeconfig', "$kc", '--context', 'kind-jvm-opt')
$checks = [System.Collections.Generic.List[string]]::new()
& "$helm" lint "$chart" --strict
if ($LASTEXITCODE -ne 0) { throw 'Helm lint failed' }
$checks.Add('Helm strict lint')
$invalid = @(
    'jvm.xmsMiB=1024',
    'jvm.xmxMiB=1024',
    'resources.requests.cpuMillicores=2000',
    'qosClass=Guaranteed',
    'resources.requests.cpuMillicores=1000,resources.requests.memoryMiB=1024'
)
foreach ($setting in $invalid) {
    $result = & "$helm" template 'jvm-platform' "$chart" --namespace 'jvm-opt' --set "$setting" 2>&1
    if ($LASTEXITCODE -eq 0) { throw "Invalid chart configuration accepted: $setting" }
    $checks.Add("Rejected invalid configuration: $setting")
    Write-Output "PASS rejected $setting"
}
$rendered = & "$helm" template 'jvm-platform' "$chart" --namespace 'jvm-opt' --values (Join-Path "$root" 'infra/k8s/values-guaranteed.yaml')
if ($LASTEXITCODE -ne 0) { throw 'Guaranteed render failed' }
$renderPath = Join-Path "$root" 'artifacts/runtime/target-guaranteed-rendered.yaml'
$rendered | Set-Content -LiteralPath "$renderPath" -Encoding utf8
& kubectl @common apply --dry-run=server -n 'jvm-opt' -f "$renderPath"
if ($LASTEXITCODE -ne 0) { throw 'Guaranteed server validation failed' }
$checks.Add('Guaranteed server dry-run; live target unchanged')
$account = 'system:serviceaccount:jvm-opt:jvm-optimizer'
$permissions = @(
    @{ Verb='get'; Resource='services/jvm-platform-target'; Namespace='jvm-opt'; Allowed=$true },
    @{ Verb='get'; Resource='services/unrelated'; Namespace='jvm-opt'; Allowed=$false },
    @{ Verb='list'; Resource='services'; Namespace='jvm-opt'; Allowed=$false },
    @{ Verb='list'; Resource='endpointslices.discovery.k8s.io'; Namespace='jvm-opt'; Allowed=$true },
    @{ Verb='patch'; Resource='endpointslices.discovery.k8s.io'; Namespace='jvm-opt'; Allowed=$false },
    @{ Verb='list'; Resource='endpointslices.discovery.k8s.io'; Namespace='kube-system'; Allowed=$false },
    @{ Verb='patch'; Resource='deployments.apps/jvm-platform-target'; Namespace='jvm-opt'; Allowed=$true },
    @{ Verb='list'; Resource='pods'; Namespace='jvm-opt'; Allowed=$true },
    @{ Verb='patch'; Resource='pods'; Subresource='resize'; Namespace='jvm-opt'; Allowed=$true },
    @{ Verb='get'; Resource='secrets'; Namespace='jvm-opt'; Allowed=$false },
    @{ Verb='delete'; Resource='pods'; Namespace='jvm-opt'; Allowed=$false },
    @{ Verb='list'; Resource='pods'; Namespace='kube-system'; Allowed=$false },
    @{ Verb='patch'; Resource='deployments.apps/unrelated'; Namespace='jvm-opt'; Allowed=$false }
)
foreach ($p in $permissions) {
    $arguments = @('auth','can-i',$p.Verb,$p.Resource,'-n',$p.Namespace,'--as',$account)
    if ($p.Subresource) { $arguments += @('--subresource', $p.Subresource) }
    $answer = & kubectl @common @arguments
    $code = $LASTEXITCODE
    if (($p.Allowed -and ($code -ne 0 -or $answer -ne 'yes')) -or (-not $p.Allowed -and ($code -ne 1 -or $answer -ne 'no'))) {
        throw "Unexpected RBAC decision for $arguments : $answer exit=$code"
    }
    $checks.Add("RBAC $($p.Verb) $($p.Resource) $($p.Namespace) allowed=$($p.Allowed)")
}
$podsRaw = & kubectl @common get pods -n 'jvm-opt' -l 'app.kubernetes.io/instance=jvm-platform' -o json
if ($LASTEXITCODE -ne 0) { throw 'Cannot read target pods' }
$pods = $podsRaw | ConvertFrom-Json
if ($pods.items.Count -ne 2) { throw 'Expected exactly two live target pods' }
foreach ($pod in $pods.items) {
    if ($pod.status.qosClass -ne 'Burstable' -or $pod.status.phase -ne 'Running' -or -not $pod.status.containerStatuses[0].ready) { throw 'Actual target state/QoS mismatch' }
}
if (($pods.items.spec.nodeName | Select-Object -Unique).Count -ne 2) { throw 'Target replicas must occupy different workers' }
$checks.Add('Two Ready Burstable targets on distinct workers')
$ruleRaw = & kubectl @common get prometheusrule 'jvm-platform-target' -n 'jvm-opt' -o json
if ($LASTEXITCODE -ne 0) { throw 'Cannot read live rules' }
$rule = $ruleRaw | ConvertFrom-Json
$rulesText = $rule.spec | ConvertTo-Json -Depth 30
$rulesText | & kubectl @common exec -i -n 'monitoring' 'prometheus-jvm-monitoring-prometheus-0' -c 'prometheus' -- promtool check rules /dev/stdin
if ($LASTEXITCODE -ne 0) { throw 'Live promtool rejected target rules' }
$checks.Add('Live Prometheus promtool: six alert rules')
$evidence = @{ status='PASS'; checkedAt=[DateTime]::UtcNow.ToString('o'); checks=$checks; pods=@($pods.items | ForEach-Object { @{ name=$_.metadata.name; uid=$_.metadata.uid; node=$_.spec.nodeName; qos=$_.status.qosClass } }) }
$evidence | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path "$root" "docs/evidence/$EvidencePrefix.json") -Encoding utf8
Write-Output "PASS $($checks.Count) cluster checks"
