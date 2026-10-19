---
tags: [kubernetes, helm, rbac, monitoring, verification]
aliases: [Проверка стенда мониторинга]
status: live-chart-verified
created: 2026-10-19
---
# Helm RBAC и наблюдаемость

Связи: [[16_Локальный_кластер_и_инструменты]], [[15_Окно_телеметрии_и_полнота]], [[02_Ресурсы_Kubernetes]], [[05_Вопросы_защиты]].

> [!theory]
> Ready приложения и успешная установка мониторинга ещё не доказывают корректность измерений. Нужно проверить реальные серии, источники, метки и временные окна. В исследовании нельзя смешивать метрики двух scrape jobs или старого и нового процесса JVM.

```mermaid
flowchart LR
    H[Helm values] --> V[Schema и guards]
    V --> A[Server dry run]
    A --> R[Deployment Ready]
    R --> S[ServiceMonitor job target]
    S --> P[Prometheus]
    K[Kubelet cAdvisor job] --> P
    P --> I[Проверка Pod UID и JVM run]
    I --> W[Collector window acceptance]
```

Requests CPU/памяти используются при планировании; лимиты ограничивают использование другими механизмами. В текущем chart requests=500m/512Mi, limits=1000m/1024Mi, поэтому фактический QoS — Burstable. Для профиля Guaranteed заданы равные request/limit CPU и memory. Server dry-run проверяет API-валидность профиля, но не является фактическим запуском пода класса Guaranteed.

$$X_{ms}\le X_{mx},\quad X_{mx}+H\le M_{lim},\quad C_{req}\le C_{lim},\quad M_{req}\le M_{lim}.$$

> [!code]
> `scripts/verify_cluster.ps1` выполняет 16 проверок: strict lint, пять отрицательных конфигураций, server dry-run Guaranteed, семь решений RBAC, фактические Ready/QoS/разные worker и promtool. `infra/k8s/charts/jvm-platform/templates/_helpers.tpl` отклоняет нарушающие ограничения values; JSON Schema проверяет типы. Проверка service account выполняется через impersonation API server, а не анализ текста Role.

Верифицировано: SA может patch только целевой Deployment, читать pods своего namespace и patch pods/resize; не может читать Secrets, удалять pods, читать pods kube-system или менять чужой Deployment. Эти права ещё не доказывают реализацию актуатора и корректный rollback. Namespace является границей доверия: право pods/resize распространяется на pods этого namespace.

Monitoring release revision 2 deployed. Target revision 1 имеет два Ready pod на разных worker. Promtool внутри настоящего Prometheus проверил шесть правил. Фактические JVM series содержат job=target, pod_uid и уникальный jvm_run_id; CPU/working set/CFS series имеют job=kubelet-cadvisor и container=target. Полное измерительное окно collector пока не проверено.

При первой установке Alertmanager не запускался: вложенный route Watchdog сохранил receiver null из defaults, а новый массив receivers его удалил. Добавление receiver null в values и последующий Helm upgrade согласовали конфигурацию. Причина — рекурсивное объединение maps и замена arrays, а не неработоспособность Kubernetes.

> [!exam]
> Доказывает ли helm --wait достоверность p99? Нет: он подтверждает готовность ресурсов по условиям Helm. Достоверность p99 требует реальной гистограммы, корректных бакетов, окна и атрибуции. Доказывает ли can-i patch pods/resize, что ресурсы изменились? Нет: необходимо проверить фактически применённые status.resources.
