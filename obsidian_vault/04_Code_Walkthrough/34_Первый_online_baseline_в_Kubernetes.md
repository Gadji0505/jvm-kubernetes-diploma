---
tags: [code, kubernetes, experiment, evidence]
aliases: [Первый live baseline, Online functional baseline]
status: live-baseline-verified
created: 2026-10-21
---

# Первый online baseline в Kubernetes

Связи: [[30_CLI_конфигурация_и_возобновление]], [[31_Linux_runner_и_идентичность_образа]], [[33_Счётчики_OOM_и_durable_safety]], [[28_Service_и_причинность_измерения]], [[27_Замкнутый_контроллер_и_границы_пробы]].

> [!theory] Что означает baseline
> Это физическое измерение фактически работающей безопасной конфигурации. Значение не задаётся константой и не извлекается из старого observation. Оно позволяет следующей пробе сравниваться с текущим состоянием в том же контексте. Одна baseline не доказывает оптимальность или качество Bayesian search.

## Что реально исполнилось

```mermaid
flowchart LR
  A[Job new / total budget1] --> B[SA token + verified Kubernetes CA]
  B --> C[Lease + Deployment/cohort + Service proof]
  C --> D[40s warmup через ClusterIP]
  D --> E[60s measured HTTP / 20RPS]
  E --> F[Prometheus + exact kernel counters]
  F --> G[Durable decision / model.tell / terminal event]
  G --> H[Readonly export и независимый audit]
```

Целевая конфигурация на каждый из2Pod: Xms128Mi/Xmx512Mi, CPU request500m/limit1000m, memory request512Mi/limit1024Mi. Новый target image содержит kernel sensor; JAR SHA совпал с файлом внутри обоих Pod. VPAOff, target restart0. Runner image/source/native dependencies закреплены, исходники не монтируются с host.

Протокол functional.json зафиксирован до измерения:20RPS,40+60s, MIXED1MiB/10000iterations, SLO200ms. Initial_points2/acquisition budget64 нужны для последующего короткого smoke пути к Bayesian mode; это не параметры научного сравнения. Первый Job запланировал только1пробу и потому выполнил только baseline.

## Данные baseline

Warmup800/800 и measured1200/1200успешных запросов; failed/dropped0, p95=3.390736ms, p99=10.189266ms. Telemetry13/13freshsteps; max source age5.307s; kernel kill delta0/restart0. Model получил1observation, pending отсутствует. Это действительные показатели одного функционального trial, а не проценты улучшения.

$$\widehat Q_p=x_{(\lfloor h\rfloor)}+(h-\lfloor h\rfloor)\left(x_{(\lceil h\rceil)}-x_{(\lfloor h\rfloor)}\right),\quad h=(n-1)p.$$
Порядковые номера здесь от0. Для p95/p99 verifier независимо сортирует записанные latency values, затем сравнивает с summary и measurement. Он также проверяет связь latency с finished_at−scheduled_at с учётом точности float wall-clock.

> [!code] Где читать доказательства
> `docs/evidence/phase-6-online-baseline/` содержит configuration, model/trials/operations hash-chain JSONL и полный request log. `scripts/export_optimizer_session.py` создаёт только readonly tokenless helper Pod после завершения writers; сверяет UID перед удалением, сохраняет byte hashes, PVC не удаляет. `scripts/verify_online_session.py` открывает реальные journals, делает semantic replay, считает raw requests/quantiles и exact kernel delta. Исходные exported bytes остаются неизменными.

Контроллер использовал HTTPS Kubernetes endpoint с projected SA token/CA и реальные ClusterIP Service origins. В route proofs loopback_proxy=false; endpoints соответствовали обоим target UID/IP/port. Secret values не входят в export: только application session directory, не projected credentials mount.

## Ошибка audit tool и её исправление

Первый verifier сравнил весь RouteProof до/после и упал, потому что observed_at должен различаться. При этом actual Service/Slice/endpoints совпали, а live trial был успешен. Проверка исправлена: exact equality применяется к identities/versions/endpoints, timestamps должны быть упорядочены и охватывать нагрузку. Исторический FAIL сохранён; повторной нагрузки для изменения результата не было.

> [!exam] Что нельзя заключить из этой пробы?
> Пока нельзя утверждать, что BO экономит ресурсы или лучше VPA/PSO. Исполнилась только physical baseline. Peak_inflight1 и keep-alive не подтверждают равную нагрузку на оба backend.13точек memory usage не являются непрерывным максимумом. Следующее доказательство — resume новым процессом с тем же PVC и actual initial/Bayesian trials; затем отдельные аварии и сравнительные серии.

> [!exam] Почему export не доказывает работающий recovery?
> Он доказывает сохранение и чтение bytes тома и возможность независимого replay. Чтобы доказать recovery контроллера, нужен новый исполняемый процесс с тем же binding/runtime, который согласует pending/actual Kubernetes state. Простое наличие файлов и успешный exporter этого не заменяет.
