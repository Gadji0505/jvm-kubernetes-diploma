# Запуск optimizer CLI

`example.json` — конфигурация собственного исследовательского стенда. `check` проверяет JSON без сети и без создания state. Реальные `new/resume/recover` требуют Kubernetes API, Prometheus и доступного напрямую Service; example предназначен для запуска внутри кластера. Linux runner собран и проверен настоящим Kubernetes Job; live online E2E выполняется отдельно.

Локальная проверка из корня проекта в PowerShell:

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = "$PWD/.tools/python;$PWD/src/optimizer-engine;$PWD/src/load-generator"
& '<путь к Python 3.12>' -m jvm_optimizer.cli check './infra/optimizer/example.json'
```

В окружении runner с config mount `/config/run.json`, state volume `/data` и optimizer ServiceAccount:

```text
python -m jvm_optimizer.cli new /config/run.json --state-dir /data/run --trials 3
python -m jvm_optimizer.cli resume /config/run.json --state-dir /data/run
python -m jvm_optimizer.cli recover /config/run.json --state-dir /data/run
```

`--trials` задаёт **общий** бюджет записанных попыток, включая baseline и interrupted/unapplied records. Resume без нового бюджета использует сохранённый schedule. `--trials 5` после трёх записей оставляет две новые попытки. Повторный resume с уже исчерпанным бюджетом не генерирует ещё пять окон. `--scales 1 1 2 2` задаёт полный schedule из четырёх RPS-множителей; уже выполненный prefix не разрешается переписать. `recover` не принимает schedule и не запускает новую нагрузку.

New требует пустой state directory; существующие файлы не удаляет и не перезаписывает. В state сохраняются normalized `configuration.json`, hash-chain journals `operations.jsonl`, `model.jsonl`, `trials.jsonl` и raw request logs. При resume конфигурация, model policies и runtime identity проверяются повторно. Pinned environment descriptor читается из ledger до обращения к Service: удалённый Service не должен блокировать rollback workload.

По умолчанию API origin — `https://kubernetes.default.svc`, token/CA читаются из стандартного ServiceAccount mount. Внешний functional verifier может явно передать `--api-server`, `--token-file`, `--ca-file`; содержимое credentials не включается в конфигурацию или журналы. Token file перечитывается KubernetesClient для каждого запроса. `--allow-loopback-api` допустим только для credential-free localhost protocol tests; proxy Service также требует явного флага в ServiceRef и не выдаётся за benchmark.

SIGINT/SIGTERM устанавливают stop event. Контроллер отменяет активную нагрузку, сохраняет interrupted log и выполняет bounded recovery до release Lease. После hard exit новый процесс открывает реальные journal locks и ожидает безопасного истечения старого Lease; default acquisition budget90s. Утрата Lease/API или несогласованная история не маскируются сообщением об успешном rollback.

После остановки по failure budget `recover` по-прежнему разрешён. Возобновление с `--reset-failure-budget` явно сохраняет reset marker при удерживаемом Lease и проверенном safe state. Следующая проба обязана заново измерить baseline; GP history не стирается. Флаг не означает, что неисправность автоматически устранена.

Коды возврата:0 — завершение/восстановление/корректная stop;2 — configuration/filesystem/policy validation error;3 — baseline не прошла SLO;1 — прочая operational ошибка;130 — неперехваченный KeyboardInterrupt. Успешный stdout содержит JSON с total attempts, observations, failures, pending trial и startup runtime identity. `configuration_valid` означает offline validation, а не готовность кластера.

Decoder отвергает unknown/duplicate fields, неподходящие enum/types, bool вместо integer, нечисловые/null значения числовых полей, nonfinite/overflow/deep JSON и документы больше1MiB. Defaults проходят ту же типизацию, что явные значения, поэтому `1`/`1.0` не разрушают fingerprint при повторном чтении.

Runtime identity содержит фактические Python/platform/machine, NumPy/aiohttp versions и SHA-256 дерева Python source engine+loadgen. Она фиксируется один раз на startup; перенос одинакового source tree не меняет digest, изменение source меняет. Переход на другой runtime не разрешается молча в прежнем эксперименте. Container image/wheel provenance добавляется при упаковке runner.

Проверки: `tests/unit/test_configuration.py` и `tests/integration/test_cli_http.py`. CLI tests запускают настоящий child interpreter и HTTP protocol servers; отдельно проверяют SIGTERM callback и hard process exit с новым Lease/rollback. Это не замена live in-cluster latency/OOM/Prometheus fault experiments.

Текущий TrialLedger schema4 требует actual initial cgroup memory event counters. Предыдущая schema3 не мигрируется автоматически: нужного initial proof в ней нет. Не удаляйте старые журналы для обхода отказа. Restore незавершённой старой операции выполняется совместимым исходным image; новое исследование создаётся отдельной сессией. Missing kernel sensor не позволяет начать новую ресурсную мутацию/числовое измерение; static resource rollback остаётся доступным.
