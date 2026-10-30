---
tags: [experiments, visualization, gc, code]
aliases: [График GC frequency и pause percentile]
status: figure-source-tests-types-visual-qa-verified
created: 2026-10-30
---

# Научный график allocation серии

Связи: [[65_Allocation_серия_частота_GC_и_percentile]], [[66_Проверяемая_таблица_allocation_и_формулы]], [[58_CPU_результаты_и_нулевые_GC_события]].

Standalone `artifacts/figures/allocation-pilot/allocation-pilot.png`300dpi(3540x2520) иSVG содержат4панели:HTTPp95/p99,mean суммарныйCPU,GCcounterincrease60s иGCpausep99. ОсьpayloadMiB логарифмическаяbase2 с реальными точками1/4/16. Линии соединяют точки, не добавляют наблюдения; CI/сглаживание отсутствуют. Указаны200RPS,40warm60measure, G1/64KiBblocks/retain0 иsame2JVMcohort.36000measuredsuccesses иcompletion100% относятся именно к measured окнам.

> [!code]
> `allocation_plot_data.load` не импортирует engine или NumPy. Он требует ровно6source hash references, нормализует Windows separators и запрещает пути за пределамиroot; сверяет bytes proof/operations, summary metrics сactualproof, затем rawreport. Независимый Prometheus auditor пересчитываетCPU/memory/heap/throttle/coverage/GC histogram; GCcount извлекается из реально доступных vectors. Все12численных CSV колонок сверяются сrawderived values; drift CSV/summary/sourcehash блокирует публикацию.

`plot_allocation_pilot.py` использует изолированный Matplotlib3.11.2/analysisNumPy2.5.4, не меняя engineNumPy2.3.5. Проверяет summary/CSV hashesдо/после, записывает provenance с18численными точками, dependencylock, builder/data-helper hashes и outputPNG/SVG hashes.4новыхtests проверяют actual3records, повреждённыеCSV/summary иsourcehash. Targeted4PASS0.050s; strict renderer/helper0errors; fullunit228PASS9.382s.

> [!theory]
> Частота GC растёт примерно172→683→1480events estimate, p99меняется3.035→2.095→2.857ms. Ни одно из этих чисел отдельно не равно GC overhead. Counterextrapolation и histogramresolution обозначены. При16MiBCPUmean30.3%суммыlimit2cores не доказывает отсутствие короткихperPodthrottle events. Одна warmed возрастающаясерия не даёт независимого causal effect payload.

PNGвизуальнопроверен: читаемыеоси/units/легенда/ограничения, no clipping. SVG bytes сохраняются безGit newline/whitespace transformations, чтобыprovenancehash оставалсяточным. QA docs/evidence/phase-7-allocation-figure-qa.json. Productionmeasurements не повторялись и не редактировались.

> [!exam]
> Что изменится, если вCSVисправить p95 вручную? Publicationbinder обнаружит несовпадение сrawMetric и откажет до созданияфинальногографика. Красивыйграфик не заменяет проверкиdenominator/units/provenance.

Следующийэтап — протоколfixed-rate independentrepeats иwarmup. Он должен определить JVMinitialization, порядок/seed/stoprules иединицуstatisticalreplication ДО данных. Нельзя использовать36тысяч HTTPзапросов как36тысяч независимыхповторов алгоритма. Maincomparisons/validationCI остаютсявпереди.
