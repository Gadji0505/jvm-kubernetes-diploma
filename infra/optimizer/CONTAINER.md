# Linux runner в kind

Актуальное дополнение phase7: direct/schema2 image собран отдельно как `jvm-opt-optimizer:0.1.0-direct`, pinned reference `docker.io/library/jvm-opt-optimizer@sha256:07b03d4f1f43ea3499c2882930173535636eb51cf85baad3f73cff8f7b109586`. Source819e2b06... совпал с проверенной рабочей версией; native dependencies2fde.../build provenanceb1a6... сохранены. Offline wheels/build,3node CRI/rootfs/config/platform и actual schema2 check Job прошли. Старый runner801a.../source9f... сохранён для старой истории. Доказательства: `docs/evidence/phase-7-direct-runner-acceptance.json`; verifier `scripts/verify_direct_runner.py`.

`probe_direct_runner.py /config/run.json` запускается только внутри read-only Linux UID10001 container с tmpfs /tmp и schema2 config mount. Скрипт монтируется как read-only test helper; он проверяет5конкретных моделей и реальные journal locks/reopen, сохраняя explicit unexecuted failure без Measurement. Это offline packaging proof. Actual check Job также не выполняет API/traffic/learning: реальные direct controller trials ещё предстоят. Старые команды/phase6 данные ниже являются историей соответствующего runtime, а не разрешением переиспользовать его для нового кода.

Dockerfile собирается из корня репозитория. Профиль рассчитан на собственный `kind-jvm-opt`, Linux/amd64 и StorageClass `standard`; он не является универсальным production deployment.

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
& './scripts/fetch_optimizer_wheels.ps1'
docker build --platform linux/amd64 -f './infra/optimizer/Dockerfile' -t jvm-opt-optimizer:0.1.0-runner .
```

Для проверки уже заполненного cache применяется `fetch_optimizer_wheels.ps1 -Offline`. Сборка устанавливает только бинарные wheels при `--network=none`, `--no-index` и `--require-hashes`. Все11 прямых/транзитивных зависимостей закреплены; wheel binaries лежат в игнорируемом `.tools/optimizer-wheels`, их имена/SHA-256 — в `build-provenance.json`. Сам lockfile должен сохраняться с LF; Dockerfile проверяет его байтовый хеш перед pip. Hash pinning проверяет идентичность выбранных артефактов; подпись издателя он не заменяет. Основание: [pip secure installs](https://pip.pypa.io/en/stable/topics/secure-installs/).

Базовый [официальный Python image](https://hub.docker.com/_/python) закреплён конкретным amd64 manifest digest. Контейнер работает от UID/GID10001, с одним потоком BLAS до запуска Python и прямым exec entrypoint, принимающим SIGTERM. Исходники engine/loadgen включены в image, не монтируются с host.

## Регистрация неизменяемого образа

```powershell
& '<Python 3.12>' './scripts/load_optimizer_kind.py' --output './docs/evidence/runner-import.json'
$provenance = Get-Content -LiteralPath './docs/evidence/runner-import.json' -Raw | ConvertFrom-Json
```

Скрипт ограничен своим кластером/образом. После `kind load` он сверяет containerd descriptor с Docker ID, rootfs diffIDs, config и platform на всех3узлах. Затем регистрирует реальную digest alias и проверяет её через CRI. Это необходимо: synthetic `import-date@digest` в `repoDigests` после archive import может присутствовать в отчёте, но не разрешаться через CRI ImageStatus. Изначальный Docker digest также может не разрешаться без image record с этим именем. Переход к mutable tag не используется. В evidence отдельно сохранены два таких ErrImageNeverPull и успешный alias Job.

## Job и постоянное состояние

```powershell
& '<Python 3.12>' './scripts/render_optimizer_job.py' check --job jvm-optimizer-check-demo --session demo --image "$($provenance.cluster_reference)" --create-claim --output './artifacts/runtime/runner-check.json'
kubectl --request-timeout=15s --kubeconfig './artifacts/runtime/kubeconfig-kind.yaml' --context kind-jvm-opt create --dry-run=server -f './artifacts/runtime/runner-check.json'
kubectl --request-timeout=15s --kubeconfig './artifacts/runtime/kubeconfig-kind.yaml' --context kind-jvm-opt create -f './artifacts/runtime/runner-check.json'
```

`--create-claim` нужен один раз для PVC `jvm-optimizer-state`. Существующий том не удаляется и не пересоздаётся. Для последующего запуска выберите новый `--job`, тот же `--session` и не передавайте `--create-claim`. Режимы `new/resume/recover`, `--trials`, `--scales`, `--reset-failure-budget` соответствуют [CLI](README.md). Сессия сохраняется в `/data/<session>`, config — в immutable ConfigMap. `new` отказывается перезаписывать существующий каталог.

Job имеет backoffLimit0 и restartPolicyNever: сбой не вызывает повторный новый запуск с пустой историей. Безопасное продолжение выполняется явным `resume/recover` из того же image/runtime/config, после recovery под Lease. Для изменения engine/runtime нужна новая сессия; уже применённый pending intent сначала восстанавливается прежним совместимым image.

Включены readOnlyRootFilesystem, ALL capabilities drop, seccomp RuntimeDefault, projected SA credentials и300s termination grace. Приложение перечитывает обновляемый token, Kubernetes CA проверяется; Secrets в manifest отсутствуют. Запросы runner250m/256Mi и limits2CPU/768Mi учитываются общей квотой; target selector его Pod не включает. PVC local-path переживает перезапуск Pod, но не потерю kind node/диска: это не HA storage. Файловый lock и Lease остаются обязательными, RWO не заменяет writer exclusion.

## Что подтверждено

`phase-6-runner-job-alias-*`: Pod завершился0, restart0, фактический UID/GID10001, bound PVC и полный runtime fingerprint совпали с Docker check. `check` не обращается к API/Prometheus и не пишет state, поэтому этот запуск подтверждает упаковку/планирование/security context, а не живой online цикл или PVC recovery. SA/TLS primitives ранее проверены отдельно; новый полный контур требует собственной проверки.

Runtime fingerprint теперь содержит действительные версии, source SHA, libc, OPENBLAS_NUM_THREADS, SHA установленного Python/native dependency tree (включая NumPy BLAS) и build-provenance SHA. RECORD читается явно: Python metadata API может скрывать отсутствующие файлы. `.pyc`, сам RECORD и внешние console scripts исключены; все учтённые importable файлы обязательны. Это идентификатор startup snapshot, не непрерывный integrity monitor и не доказательство одинакового hardware/noisy-neighbor поведения.

## Первый actual online run

`functional.json` сохраняет20RPS/40swarmup/60smeasure, но задаётinitial_points2/searchbudget64 для короткой проверки пути к Bayesian mode. Это не сравнительный протокол. Job `jvm-optimizer-online-6-5a-new`, session `online-6-5a`, totalbudget1 выполнил baseline и завершился0; данные находятся в docs/evidence/phase-6-online-baseline. Новый process должен использовать `resume`, тот жеsession/config/image/PVC и TOTALbudget3; не `new` и не additionalbudget3.

`export_optimizer_session.py --session online-6-5a --output <новый workspace directory>` отказывается читать active writer, создаёт собственный tokenless readonly exporter Pod, сохраняет файлы с byte hashes и удаляет только этого exporter после проверки UID. `verify_online_session.py <export directory> --attempts 1` проверяет реальные hash chains/replay, raw requests, quantiles, kernel delta и route brackets без изменения исходных bytes. Экспорт не заменяет controller recovery.

Helper загрузки image теперь разрешает ровно2собственных artifacts: `--image jvm-opt-target:0.1.0-oom` либо default optimizer. Helmimage.digest имеет приоритет надtag; текущий chart закрепляет target0d60df22... . Пустой digest поддерживается только как явный development override, live run использует immutable reference.

Продолжение выполнено: новый Job с режимом `resume` и общим бюджетом3 добавил ровно две пробы: начальное предложение откатилось, байесовское — принято. Всего получены3наблюдения без технических сбоев. Последующий `recover` не изменил bytes model/trials/request files. Независимая проверка target подтвердила Xms192/Xmx512, CPU450/1000m и memory512/1024MiB. Данные: phase-6-online-three-trials/ и phase-6-online-recovered-three/. Exporter дополнительно проверяет завершённость Jobs и использует read-only shared nonblocking journal locks; отказ при активном writer проверен на работавшем resume.

## Проверка остановки процесса

`scripts/fault_optimizer_process.py` работает только с attested собственным optimizer Job. После durable measuring и появления настоящих request records режим `--signal kill` останавливает главный CRI container timeout0; `--signal term` посылает SIGTERM главному Python PID1. Проверены реальные exit137/JobFailed и exit0/JobComplete соответственно. Нельзя заменить это `os._exit()` в exec child: основной процесс тогда остался бы жив. Для нового recover после crash требуется выдержать весь monotonic Lease observation interval60+5s; acquire timeout90s.

Actual pending crash trial4 восстановлен новым Job без новых HTTP и fabricated score; данные phase-6-online-crash-pending/ и phase-6-online-crash-recovered/. Periodic remeasure trial5 остановлен SIGTERM с interrupted footer; конфигурация в этом случае совпадала с safe_before, что ограничивает вывод о resource rollback. Текущая сессия имеет3observations/2failure/5attempts; journal/file prefixes сохранены.


Функциональная кампания online-6-5a завершила9попыток (не сравнительный benchmark):5observations/4failures/pendingnull. После explicitreset7 выполнен новый realbaseline с сохранением старой истории. Trial8 принят: actualsafe Xms192/Xmx448MiB,CPU400/1200m,memory448/896MiB. В trial9 физический Kubernetes group OOM дал local victims3/group1 и main CRI OOMKilled137; controller записал ServiceRouteError, не создал measurement9 и откатил candidate к safe8. Все2000HTTPrequests9 были успешны; распределение по Pod не измерено. Исходный faulthelper FAIL на неверной localmax-проверке сохранён; independent physical/recovery proofs проверены, parentbeforecounterdelta не заявляется. Источники: docs/evidence/phase-6-online-kube-oom-recovered/, phase-6-online-kube-oom-physical-proof.json иphase-6-online-kube-oom-recovery-proof.json. Старый faultedPod/fixture отсутствуют, оба safePod restart0. Helm defaults не обновлять поверх этой bound history; дальнейшее изменение engine source требует новой сессии/runtime binding. Сравнения direct/static/random/VPA/BO, абляции и статистика ещё не выполнены.
