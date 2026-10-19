param()
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$root = Split-Path -Parent "$PSScriptRoot"
$kc = Join-Path "$root" 'artifacts/runtime/kubeconfig-kind.yaml'
$dropin = @'
# Owned by diploma jvm-opt; keep source cAdvisor observations fresher than the 15s policy.
[Service]
ExecStart=
ExecStart=/usr/bin/kubelet $KUBELET_KUBECONFIG_ARGS $KUBELET_CONFIG_ARGS $KUBELET_KUBEADM_ARGS $KUBELET_EXTRA_ARGS --housekeeping-interval=2s
'@
foreach ($node in @('jvm-opt-control-plane', 'jvm-opt-worker', 'jvm-opt-worker2')) {
    $cluster = & docker inspect --format '{{index .Config.Labels "io.x-k8s.kind.cluster"}}' "$node"
    if ($LASTEXITCODE -ne 0 -or $cluster -ne 'jvm-opt') { throw "Cannot prove ownership of $node" }
    $remote = '/etc/systemd/system/kubelet.service.d/90-jvm-opt-cadvisor.conf'
    $existing = & docker exec "$node" sh -c 'if test -f /etc/systemd/system/kubelet.service.d/90-jvm-opt-cadvisor.conf; then cat /etc/systemd/system/kubelet.service.d/90-jvm-opt-cadvisor.conf; fi'
    if ($LASTEXITCODE -ne 0) { throw "Cannot inspect kubelet drop-in on $node" }
    if (($existing -join "`n").Trim() -ne $dropin.Trim()) {
        if ($existing) { throw "Existing custom drop-in differs on $node; inspect before overwriting" }
        $dropin | & docker exec -i "$node" sh -c 'cat > /etc/systemd/system/kubelet.service.d/90-jvm-opt-cadvisor.conf'
        if ($LASTEXITCODE -ne 0) { throw "Cannot write owned kubelet drop-in on $node" }
        & docker exec "$node" sh -c 'systemctl daemon-reload && systemctl restart kubelet'
        if ($LASTEXITCODE -ne 0) { throw "Cannot restart owned kubelet on $node" }
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    do {
        $cmdline = & docker exec "$node" sh -c 'pid=$(systemctl show -p MainPID --value kubelet); if test "$pid" -gt 0; then tr "\000" " " < /proc/$pid/cmdline; fi'
        if ($LASTEXITCODE -ne 0) { throw "Cannot inspect actual kubelet arguments on $node" }
        if ($cmdline -match '(?:^| )--housekeeping-interval=2s(?: |$)') { break }
        if ([DateTime]::UtcNow -gt $deadline) { throw "Kubelet did not apply housekeeping interval on $node" }
        Start-Sleep -Seconds 1
    } while ($true)
    Write-Output "PASS $node actual kubelet --housekeeping-interval=2s"
}
& kubectl --request-timeout=20s --kubeconfig "$kc" --context 'kind-jvm-opt' wait --for=condition=Ready nodes --all --timeout=60s
if ($LASTEXITCODE -ne 0) { throw 'Cluster nodes are not Ready after source cadence configuration' }
