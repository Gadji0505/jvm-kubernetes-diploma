# Самообучающаяся система автоматической оптимизации параметров JVM и ресурсов подов в Kubernetes на основе online Bayesian Optimization и гибридных метаэвристик

Автор: Шурпаев Гаджи-Ата Шапиевич.

Академический текст, 2026. Основное исследование включает серии калибровки, блокированное сравнение трёх методов и независимую проверку выбранных конфигураций.

## Содержание

1. Введение — [01_intro.md](01_intro.md).
2. Теоретические основы — [02_theoretical_part.md](02_theoretical_part.md).
3. Архитектура и алгоритмы — [03_architecture_and_algorithms.md](03_architecture_and_algorithms.md).
4. Эксперименты и результаты — [04_experiments_and_results.md](04_experiments_and_results.md).
5. Заключение — [05_conclusion.md](05_conclusion.md).
6. Список источников — [06_references.md](06_references.md).

## Обозначения

JVM — Java Virtual Machine; GC — сборка мусора; SLO — ограничение качества сервиса; GP — Gaussian Process; BO — Bayesian Optimization; EI — Expected Improvement; LCB — Lower Confidence Bound; PSO — Particle Swarm Optimization; BFO — Bacterial Foraging Optimization. RPS — число запросов в секунду. MiB = $2^{20}$ байт, KiB = $2^{10}$ байт, 1000m CPU = одно ядро процессорного времени.
