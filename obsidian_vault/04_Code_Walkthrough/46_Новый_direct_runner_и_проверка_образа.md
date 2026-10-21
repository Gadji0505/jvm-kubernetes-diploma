---
tags: [docker, kubernetes, provenance, reproducibility, code]
aliases: [Как доказать что кластер запускает новый direct код]
status: live-packaging-verified
created: 2026-10-21
---

# Новый direct runner и проверка образа

Связи: [[45_Конфигурация_direct_и_общий_CLI]], [[44_Durable_direct_поиск_и_физический_бюджет]], [[31_Linux_runner_и_идентичность_образа]], [[34_Первый_online_baseline_в_Kubernetes]], [[36_Авария_оптимизатора_и_штатная_остановка]].

## Зачем новый image и отдельная сессия

Schema2/DirectOptimizer появились после исходной phase6 кампании. Её runtime source9f... закреплён журналом. Подмена исходников в той же истории разрушила бы воспроизводимость даже при одинаковой версии engine0.1.0. Поэтому собран отдельный тег `jvm-opt-optimizer:0.1.0-direct`; прежний0.1.0-runner и digest801a... сохранены.

Реальный новый manifest/index descriptor:

`docker.io/library/jvm-opt-optimizer@sha256:07b03d4f1f43ea3499c2882930173535636eb51cf85baad3f73cff8f7b109586`

Source SHA-256: `819e2b06d08eb592ee7f860b259a3760f9f18e99e18947400a139a4cecba426b`.

> [!theory]
> Tag удобен для сборки, но не доказывает содержимое запуска. Content descriptor связывает байты image; runtime дополнительно связывает Python/native dependencies и импортируемые исходники. Эти уровни проверяются совместно, поскольку наличие repoDigest в отчёте ещё не гарантирует, что CRI разрешит такое имя.

В `load_optimizer_kind.py` добавлено ровно одно разрешённое собственное имя. Guard на точные3узла jvm-opt и сравнение rootfs/config/platform не ослаблены. Kind import дал разрешаемую CRI alias на всех узлах. Новая загрузка не переименовывала старый тег и не удаляла его manifest.

## Фактические проверки

Docker29.8.2 доступен; все3kind nodes Ready/Kubernetes1.36.4, target2/2Running/restart0 при начале шага. Offline cache11закреплённых wheels проверен; сборка использовала прежний pinned Python3.12.14 base и no-network dependency install. Docker check schema2 выполнился в network=none/read-only container и дал configuration_valid. Полный config hash совпал с Windows check:3b46f156... . Python/native dependency digest2fde... и build provenanceb1a6... совпали с прежними закреплёнными wheels; source изменился ожидаемо.

Сохранённый `scripts/probe_direct_runner.py` монтируется read-only в тестовый контейнер; он не входит в image как production entrypoint. Он требует фактические UID10001 и root mount ro, затем для каждого метода создаёт временный model journal: ask baseline → close → reopen exact pending → explicit failure. Ни API-запроса, ни Measurement не создаётся; failure прямо помечен как неисполненный packaging probe. Так проверяются настоящие Linux locks/fsync и concrete factory, без выдачи теста за физическую пробу JVM.

```mermaid
sequenceDiagram
    participant D as Docker build
    participant I as Guarded kind importer
    participant K as Three owned nodes
    participant J as Check Job
    participant V as Artifact verifier
    D->>I: new content descriptor
    I->>K: import and attest rootfs/config/platform
    K-->>I: addressable pinned CRI aliases
    J->>K: run exact digest, schema2 check
    J-->>V: actual Pod identity and runtime JSON
    D-->>V: offline check and model probe
    V->>V: compare runtime, security, PVC and old image
```

Создан отдельный Job `jvm-optimizer-direct-check-7-0d`: server dry-run и create прошли; actual Pod Succeeded/exit0/restart0, UID/GID10001, readOnlyRootFilesystem, drop ALL, RuntimeDefault seccomp и optimizer SA подтверждены Kubernetes status/spec. ServiceAccount token и kube-root-ca проецируются; их содержимое не сохраняется в evidence. PVC остался Bound с тем же UID. CLI output побитно по JSON-значениям совпал с Docker offline check.

> [!code]
> `verify_direct_runner.py` читает сохранённые Docker/CRI/Job/Pod/PVC/check/probe artifacts. Он проверяет owner UID Job→Pod, exact image alias на actual node, exit/restart/user/security fields, projected volume sources, равенство runtime/config hash и сохранение old image. Итог — `docs/evidence/phase-7-direct-runner-acceptance.json`. Он не обращается к live API и не изменяет старые model/request exports.

## Что этот шаг ещё не проверил

Check запускается внутри Kubernetes, но сам CLI check не обращается к Kubernetes/Prometheus и не генерирует трафик. Projected credentials подтверждают mount contract, а не успешный authenticated API call. Offline journal probe подтверждает файловую механику моделей, а не полный controller recovery на PVC. Следующий шаг должен выполнить реальные baseline/candidates каждого direct метода с прогревом/измерением и raw audit. Сравнения алгоритмов, пилот нагрузки, равные бюджеты, повторы и статистика ещё отсутствуют.

> [!exam]
> **Почему image version0.1.0 совпадает, хотя код разный?** Версия пакета сама по себе не достаточный идентификатор. Контур фиксирует content descriptor/source/dependency/provenance digests; именно их изменение запрещает незаметное продолжение прежней сессии. Release version будет оформлена отдельно при итоговой поставке.

> [!exam]
> **Зачем fail в probe, если ничего не исполнялось?** Это временная packaging history, а не исследовательский журнал. Она проверяет реальную ветку explicit failure без выдуманного objective; scope и причина говорят, что физическая проба не выполнялась. Эти записи не входят в статистику JVM.
