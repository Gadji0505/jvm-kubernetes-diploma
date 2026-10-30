---
tags: [kubernetes, recovery, experiments, code]
aliases: [Новая JVM cohort после Docker restart]
status: actual-maintenance-verified
created: 2026-10-30
---

# Новая cohort штатным rollout

Связи: [[61_Аллокации_GC_и_номинальная_интенсивность]], [[52_Обслуживание_и_завершённый_rollout_intent]], [[55_Независимый_baseline_и_пилот_давления]].

После Docker restart обе Java containers имели restartCount1. ReadinessTrue означает готовность обслуживать запросы, но не удовлетворяет экспериментальному условию новой JVM cohort без перезапусков. Fresh preflight правильно отказал; его gate не изменялся.

Вместо удаления Pod или ручного изменения intent выполнены две явные operator операции: Xms128→192→128MiB. Xmx512MiB,CPU500/1000m,RAM512/1024MiB постоянны. Временная конфигурация допустима в исходном search space. Это обслуживание без traffic/model.tell/J; промежуточная конфигурация не считается кандидатом поиска или performance observation.

> [!code]
> `initialize_research_baseline.initialize` получает production KubernetesLease, вызывает RolloutActuator.recover, сравнивает actual config/DeploymentUID с expected, затем apply/accept. Failure после apply вызывает rollback. Actor сохраняет durable intents, проверяет whole-spec и ждёт новые Pod при изменении template. Оба вызова завершились PASS/new_podsTrue; временные CA/token удалены finally. Первый historical preflight использовался только как expected config/UID, а не как утверждение fresh runtime; live recovery и actual config проверены actor. Между двумя операциями выполнен полный новый192MiB preflight.

Independent check прочитал оба hash-chained Journal, сравнил before/after PodUID sets (по2,не пересекаются), restart/OOM0, terminal research_baseline_ready и отсутствие controller_measurement. Final actual preflight подтвердил128/512 heap и исходные resources/kernel/JAR, readiness, terminal writers,VPAOff; финальные PodUID совпали с128MiB report. Evidence: `docs/evidence/phase-7-cohort-refresh-proof.json`, оба operator journals/reports и `phase-7-allocation-preflight.json`.

> [!theory]
> Новый Pod UID не доказывает одинаковое состояние JIT или идентичную GC history. Обслуживание создаёт новую начальную cohort, после которой требуется заранее заданный прогрев. Historical CPU2M series использовала прежние JVM; нельзя смешивать её с будущей allocation series как paired повтор.

> [!exam]
> Почему не сбросить restartCount в проверке? Это status kubelet, отражающий реальные события. Исключение скрыло бы смену runtime. Явное обслуживание с новыми UID и повторный actual preflight сохраняют историю и дают проверяемую исходную точку.

Следующий шаг: API parameter probes всех allocation размеров, проверка места, immutable configs/manifests/seals и последовательные B1 Jobs по `docs/pilot-allocation-plan.md`. Новых allocation измерений на данном этапе нет.
