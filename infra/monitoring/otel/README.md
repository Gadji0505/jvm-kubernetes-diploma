# OTLP metrics and Grafana

Java target-service exports the same measured workload/JVM events through Micrometer Prometheus and Micrometer OTLP. There is one authoritative process UUID. OTLP resource service.instance.id and data-point jvm_run_id match `/configuration`; k8s.pod.uid is a separate Downward API identity. No Java Agent is needed for this metrics path.

The chart enables OTLP at5s with cumulative counters and seconds-based histogram bounds. The standalone JAR defaults to disabled; opt in with OTLP_METRICS_ENABLED=true and OTLP_METRICS_URL=http://HOST:4318/v1/metrics. Export failure is logged by the background registry; connect/read budgets are1s/2s, and it does not change the HTTP workload's success response.

The Collector config is validated by the real pinned0.163.1 binary. Jobs are target/direct, target-otel/application through Collector and otel-collector/self telemetry. Exported application metrics have an otel_ prefix. Keep these source selectors in any query: adding the two completion counters double counts the same logical work. Source timestamps remain enabled; a healthy gateway scrape alone does not prove fresh application data.

After building the JAR with Maven verify and a running own monitoring/kind environment:

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
python './scripts/smoke_otel.py' --java '<JDK21 java.exe>'
python './scripts/install_otel.py'
docker build --tag jvm-opt-target:0.1.0-otel './src/target-service'
& './.tools/bin/kind.exe' load docker-image jvm-opt-target:0.1.0-otel --name jvm-opt
. './scripts/helm_environment.ps1'
& './.tools/bin/helm.exe' upgrade --install jvm-platform './infra/k8s/charts/jvm-platform' -n jvm-opt --kubeconfig './artifacts/runtime/kubeconfig-kind.yaml' --kube-context kind-jvm-opt --wait --timeout 4m
python './scripts/verify_monitoring.py'
```

Use the project Python with requirements from pyproject.toml and the tool requirements in infra/k8s/vpa/requirements-tools.txt. Installers verify ownership of the existing cluster. Do not run a fresh Helm upgrade during a pending optimization trial: restore/complete its durable intent first. The monitoring helpers are setup/verifiers, not online optimizer controllers.

`build_dashboards.py` is the source for three JSON dashboards under infra/monitoring/dashboards. To edit a panel, change the generator and regenerate. `verify_monitoring.py` writes the matching ConfigMap, waits for exact Grafana panel signatures, checks every query and correlates both live Pod/JVM identities. Each target receives24 allocation requests over the Pod proxy to prove counter delivery. This is functional traffic, not a direct-Service latency benchmark.

`render_grafana.mjs` uses the bundled Node Playwright package and local Chrome in a fresh headless profile. It logs into the local Grafana origin once, blocks external browser traffic, captures actual dashboard PNGs and verifies process cleanup. Its PNGs must also be inspected visually. It never changes the user's Chrome profile or writes Grafana credentials to evidence. Grafana uses the existing private Secret; its single SQLite/PVC instance runs WAL with Recreate updates. Monitoring values retain fixed CPU/memory budgets.

Collector is a single gateway with64Mi request/256Mi limit, Go memory budget192MiB and memory-limiter threshold160MiB. The Prometheus cache expires points after20s. A gateway restart loses its cache and causes a visible metrics gap until the next publication. Multi-gateway balancing/aggregation is outside this fixed laboratory topology and must be designed before increasing replicas.

Current proofs: Java19tests; local actual JAR/Collector runa6714f1730a9; live cluster rund837fe6a070f; Grafana visual run2dcfe336844a. Source/protocol fixtures do not establish optimization efficacy. End-to-end controller and comparative experiments remain separate stages.
