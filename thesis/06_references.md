# Список источников

Даты проверки электронных источников: 19.10.2026. Версии, использованные для развёртывания, фиксируются отдельно в build/manifests и не определяются автоматически по latest-страницам.

1. Oracle. The java Command. Java Platform Standard Edition 21. [Официальная документация](https://docs.oracle.com/en/java/javase/21/docs/specs/man/java.html).
2. Oracle. Garbage-First Garbage Collector. Java 21 GC Tuning Guide. [Официальная документация](https://docs.oracle.com/en/java/javase/21/gctuning/garbage-first-g1-garbage-collector1.html).
3. Kubernetes Authors. Resource Management for Pods and Containers. [Официальная документация](https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/).
4. Kubernetes Authors. Resize CPU and Memory Resources assigned to Containers. [Официальная документация](https://kubernetes.io/docs/tasks/configure-pod-container/resize-container-resources/).
5. Rasmussen C. E., Williams C. K. I. Gaussian Processes for Machine Learning. MIT Press, 2006. Chapter 2. [Текст авторов](https://gaussianprocess.org/gpml/chapters/RW2.pdf).
6. Snoek J., Larochelle H., Adams R. P. Practical Bayesian Optimization of Machine Learning Algorithms. Advances in Neural Information Processing Systems 25, 2012. [Авторская версия](https://arxiv.org/abs/1206.2944).
7. Spring Authors. Spring Boot System Requirements. [Официальная документация](https://docs.spring.io/spring-boot/system-requirements.html).
8. Prometheus Operator Authors. Getting Started. [Официальная документация](https://prometheus-operator.dev/docs/developer/getting-started/).
9. Prometheus Authors. HTTP API. [Официальная документация](https://prometheus.io/docs/prometheus/latest/querying/api/).
10. aiohttp Authors. Client Reference. [Официальная документация](https://docs.aiohttp.org/en/stable/client_reference.html).

11. Micrometer Authors. OTLP registry1.15.12. [Документация](https://docs.micrometer.io/micrometer/reference/1.15/implementations/otlp.html).
12. OpenTelemetry Authors. Collector Prometheus Exporter. [Исходник и документация0.163.0](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.163.0/exporter/prometheusexporter/README.md).
13. OpenTelemetry Authors. Collector internal telemetry. [Документация](https://opentelemetry.io/docs/collector/internal-telemetry/).
14. Kubernetes Autoscaler Authors. VPA1.7.1 API. [Документация](https://github.com/kubernetes/autoscaler/blob/vertical-pod-autoscaler-1.7.1/vertical-pod-autoscaler/docs/api.md).
15. Grafana Labs. Grafana database configuration and SQLite WAL. [Документация](https://grafana.com/docs/grafana/latest/setup-grafana/configure-grafana/#database).

Дополнительно проверены21.10.2026:

16. Oracle. Garbage-First Garbage Collector Tuning. Java21. [Документация](https://docs.oracle.com/en/java/javase/21/gctuning/garbage-first-garbage-collector-tuning.html).
17. Oracle. Available Collectors. Java21. [Документация](https://docs.oracle.com/en/java/javase/21/gctuning/available-collectors.html). Используется для версионной семантики UseZGC/ZGenerational; перенаправления других страниц на более новые JDK не считаются источником поведения Java21.
18. Oracle. Java HotSpot Virtual Machine Performance Enhancements. Java21. [Документация](https://docs.oracle.com/en/java/javase/21/vm/java-hotspot-virtual-machine-performance-enhancements.html).
19. Oracle. Semaphore API. Java21. [Документация](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/Semaphore.html).

20. Linux Kernel Authors. Control Group v2: memory.events, memory.events.local, memory.oom.group. [Документация](https://docs.kernel.org/admin-guide/cgroup-v2.html). Проверено21.10.2026.


### Методика повторов и прогрева (проверено2026-10-30)

- NIST/SEMATECH. Randomized block designs. https://www.itl.nist.gov/div898/handbook/pri/section3/pri332.htm
- NIST/SEMATECH. Confidence Limits for the Mean. https://www.itl.nist.gov/div898/handbook/eda/section3/eda352.htm
- BarrettE.,Bolz-TereickC.F.,KillickR.,MountS.,TrattL. Virtual Machine Warmup Blows Hot and Cold. OOPSLA2017. https://soft-dev.org/pubs/html/barrett_bolz-tereick_killick_mount_tratt__virtual_machine_warmup_blows_hot_and_cold_v6/

### CPU bandwidth (проверено 2026-10-31)

- Linux Kernel Authors. CFS Bandwidth Control. [Документация](https://docs.kernel.org/scheduler/sched-bwc.html). Описание механизма quota/period; имена управляющих файлов в разделе Management относятся к cgroup v1.
- Linux Kernel Authors. Control Group v2, CPU controller. [Документация](https://docs.kernel.org/admin-guide/cgroup-v2.html#cpu). Интерфейсы cpu.max и cpu.stat; дополняет источник 20, а не представляет отдельное эмпирическое исследование JVM.

### Семантика исторической телеметрии (проверено 2026-10-31)

- Oracle. CompilationMXBean, Java SE 21. [Документация](https://docs.oracle.com/en/java/javase/21/docs/api/java.management/java/lang/management/CompilationMXBean.html). Приблизительное накопленное elapsed time компиляции и суммирование compiler threads.
- Prometheus Authors. Querying basics, staleness/lookback. [Документация](https://prometheus.io/docs/prometheus/latest/querying/basics/#staleness). Применено при сопоставлении evaluation grid с отдельными age queries; дополняет источник 9 об HTTP API.

### Аналоги и смежные выпускные работы (проверено 2026-10-31)

- Guniguntala D., Chalasani K. Bayesian Optimization and Java Performance in Kubernetes. JDConf 2022. [Официальное описание](https://learn.microsoft.com/en-us/shows/jdconf-2022/bayesian-optimization-and-java-performance-in-kubernetes). Просмотрено описание, не воспроизведено видео или код.
- Valladares S. Contextual GP bandits for performance autotuning. Магистерская работа, Politecnico di Milano, 02.10.2020, учебный год 2019/2020. [Запись репозитория](https://www.politesi.polimi.it/handle/10589/166259). Метаданные/аннотация; PDF недоступен.
- Cereda S. Constraint-aware performance autotuning in live production environment. Докторская работа, Politecnico di Milano, запись от 13.12.2022; защита 13.01.2023. [Репозиторий](https://www.politesi.polimi.it/handle/10589/195585), [объявление защиты](https://www.deib.polimi.it/allegati/eventi/2568/esame_finale_13gennaio2023-cereda.pdf). Полный текст не разобран.
- Gadikota B. T. Orchestrating Contextual Bandits Algorithm for Resource Scheduling in Kubernetes on Multiple Cloud Environments using Linear regression model. Магистерская работа, National College of Ireland, 2024; запись размещена 15.07.2025. [Репозиторий](https://norma.ncirl.ie/8098/). Метаданные/аннотация.
- Väänänen E. Experimental evaluation of time series methods for predicting resource usage of Kubernetes pods. Магистерская работа, University of Oulu, 15.05.2025, 89 с. [Метаданные](https://oulurepo.oulu.fi/handle/10024/55961?show=full). Полный текст restricted access; методы и результаты здесь не приписываются работе без чтения.

- Пилот совместной и раздельной настройки. [Сводка проверочных окон и хеши](../outputs/axis-pilot/summary.json); [закреплённый план](../docs/evidence/axis-pilot-plan-20261201/plan.json).
