# Самообучающаяся система автоматической оптимизации параметров JVM и ресурсов подов в Kubernetes на основе online Bayesian Optimization и гибридных метаэвристик

Автор: Шурпаев Гаджи-Ата Шапиевич.

Рабочий академический текст, 2026. Версия согласуется с исходным кодом и контрольными коммитами. Эмпирические выводы добавляются только после соответствующих экспериментов; численные unit-тесты не считаются испытаниями Kubernetes.

## Содержание

1. Введение — [01_intro.md](01_intro.md).
2. Теоретические основы — [02_theoretical_part.md](02_theoretical_part.md).
3. Архитектура и алгоритмы — [03_architecture_and_algorithms.md](03_architecture_and_algorithms.md).
4. Эксперименты и результаты — [04_experiments_and_results.md](04_experiments_and_results.md).
5. Заключение, рабочая редакция — [05_conclusion.md](05_conclusion.md).
6. Список источников — [06_references.md](06_references.md).

## Обозначения

JVM — Java Virtual Machine; GC — сборка мусора; SLO — ограничение качества сервиса; GP — Gaussian Process; BO — Bayesian Optimization; EI — Expected Improvement; LCB — Lower Confidence Bound; PSO — Particle Swarm Optimization; BFO — Bacterial Foraging Optimization. RPS — число запросов в секунду. MiB = $2^{20}$ байт, KiB = $2^{10}$ байт, 1000m CPU = одно ядро процессорного времени.
