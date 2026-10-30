---
tags: [experiments, gc, reproducibility, code]
aliases: [Почему три allocation sessions не три повтора]
status: frozen-before-any-allocation-job
created: 2026-10-30
---

# Фиксация allocation кампаний

Связи: [[61_Аллокации_GC_и_номинальная_интенсивность]], [[62_Новая_cohort_штатным_rollout]], [[59_CPU2M_калибровка_и_исходы]].

После восстановления cohort fresh actual preflight прошёл. Шесть отдельных API-proxy запросов подтвердили ALLOCATION1024/4096/16384KiB на обоих Pod: allocatedBytes1048576/4194304/16777216, cpuIterations0, retainedBytes0. Это проверка принятия параметров; latency проб не является performance dataset. Они немного прогревают приложение, что относится к warmed-history ограничениям.

Созданы `infra/optimizer/pilot-allocation-1.json` … `-3.json`; каждый staticB1seed41,200RPS,40warm60measure, ALLOCATION/block64KiB/cpu0/retain0. CLI check всех конфигураций подтвердил source819e/NumPy2.3.5. Host dependency fingerprint отличается от прежнего checkpoint и записан в выводе CLI; Linux runner остаётся pinned07b03, runtime при будущем запуске требуется сверить отдельно. Совпадение host source SHA само по себе не подтверждает весь runtime.

> [!code]
> Production parse_configuration и render проверили строгую policy и physical budget. Kubernetes server dry-run принял все3immutable ConfigMap/Job manifests, не создав объектов. Общий `phase-7-allocation-plan-lock.json` содержит raw/canonical config и manifest hashes для каждой session; ZIP фиксирует plan/config/manifest/seal до любого Job. `phase-7-allocation-preparation-proof.json` подтверждает byte hashes, schedule и actual6probes. Неиспользованный ошибочный import в первом подготовительном вызове завершился до файловых изменений; затем конфигурации созданы и проверены успешно.

> [!theory]
> Разные размеры allocation требуют разных policy contexts, поэтому используются три отдельных журнала B1. Это не один непрерывный поиск B3 и не три независимых statistical repeats: нагрузка различается, cohort/time/GC history общие. Клиентская scales1 сохраняет200RPS; нельзя случайно использовать CPU scales10/20/40 и получить иной offered rate.

Storage receipt хранит actual host free и guest PV free отдельно; минимум512MiB прошёл. Guest capacity не физическая гарантия места Windows; перед первым Job и между sessions проверка повторяется при изменении среды. Первое непринятое измерение останавливает всю лестницу, остальные frozen configs могут остаться неиспользованными. Их наличие не означает выполненные experiments.

> [!exam]
> Что гарантирует dry-run? API schema/admission принятие манифеста в текущей среде. Он не доказывает Running Pod, доступность image, полноценную telemetry или соблюдение SLO. Это проверяется только фактическим Job и его журналами.

Нагрузочные Job ещё не создавались. До первого запуска нужен отдельный allocation outcome/header/frozen context audit поверх generic replay и независимого Prometheus verifier; CPU2M-specific auditor нельзя применять с прежними CPU2M hardcoded assumptions. После каждого terminal исход сохраняется независимо от успешности; first rejection stop не ослабляется.
