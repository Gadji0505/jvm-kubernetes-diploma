---
tags: [kubernetes, cgroups, resources]
aliases: [Requests и limits]
status: foundational
created: 2026-10-19
---
# Ресурсы Kubernetes

Связи: [[01_Память_JVM_и_GC]], [[04_Архитектура_и_код]], [[05_Вопросы_защиты]].

> [!theory]
> Scheduler выбирает узел с учётом requests и других ограничений. Limit применяется в исполнении через механизмы ОС. Request, limit и фактическое usage — три разные величины. Снижение request освобождает планируемую ёмкость, но само по себе не уменьшает RSS процесса.

CPU задаётся в ядрах или millicores: 1000m = одно CPU времени исполнения. В cgroups v2 ограничение `cpu.max` задаёт quota и period, а относительные веса отражаются через `cpu.weight`. Статистика `cpu.stat` помогает увидеть throttling. Стенду нужны реальные quota/period и версия ядра: упрощённое слово «CFS» не заменяет проверку текущего scheduler и реализации bandwidth control.

Память контейнера ограничивается `memory.max`; `memory.current` показывает текущий учёт cgroup, `memory.events` — события, включая OOM. Java OutOfMemoryError и kernel OOM kill не тождественны. Первое возникает внутри JVM, второе может завершить процесс без Java stack trace.

QoS зависит от конфигурации requests/limits контейнеров Pod. Выбор Guaranteed/Burstable влияет на поведение при дефиците ресурсов, но не превращает сервис в гарантированно соблюдающий latency SLO. В проекте должны быть проверяемые варианты, а не только название класса в тексте.

In-place resize и изменение Xmx — разные действия. Resize может менять ресурсы контейнера при поддержке API, kubelet и runtime; новый предел не означает, что JVM автоматически изменила стартовый Xmx. Успех HTTP PATCH ещё не означает, что resize уже применён: проверяются status и conditions.

> [!code]
> `infra/k8s` хранит ресурсы и RBAC; actuator будет читать API и ждать фактического состояния. Адаптер не должен принимать Deployment generation за доказательство готовности новых подов. VPA baseline работает отдельно от собственного контроллера.

> [!exam]
> Может ли увеличение CPU limit снизить паузы? Может увеличить доступное CPU для GC и запросов, но эффект зависит от конкуренции на узле. Проверять нужно throttling, latency и GC вместе, а не выводить причинность из одного графика.

Источники: [Resource management](https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/), [In-place resize](https://kubernetes.io/docs/tasks/configure-pod-container/resize-container-resources/).
