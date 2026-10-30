---
tags: [experiments, spreadsheets, reproducibility, code]
aliases: [Completion и goodput в научной таблице]
status: xlsx-csv-render-recalculation-verified
created: 2026-10-30
---

# Проверяемая таблица allocation и формулы

Связи: [[65_Allocation_серия_частота_GC_и_percentile]], [[48_Проверяемый_XLSX_и_расчёт_целевой_функции]], [[64_Аудит_калибровки_и_порядок_сессий]].

`outputs/allocation-analysis/allocation-calibration.xlsx` содержит2листа: Результаты и Наблюдения. Три исходных measured окна сохранены отдельно от24формул расчёта. CPU/latency/GC входные числа не округляются при хранении, формат меняет только отображение. Source citations рядом с raw rows содержат session и SHA256 allocation-proof. В summary обозначены warmed cohort,40sпрогрев/60sизмерение и отсутствие независимых repeats/CI.

> [!theory]
> Completion=Succeeded/Scheduled, goodput=Succeeded/Duration, CPU utilization=mean summed cores/summed limits. Для всех3окон completion1 и goodput200/s. CPUutil12.46/12.92/30.30%. Общий limit2cores — сумма двух Pod limits, не числоCPU всейDockerVM. Counts и длительность берутся из source cells, а не из текстовых labels.

> [!code]
> `outputs/allocation-analysis/build.mjs` использует bundled @oai/artifact-tool. До authoring выполнен artifact marker; зависимости подключены junction к bundled runtime. Builder проверяет SHA256 всех inputproof/operations по summary, пишет typed raw inputs и24formula references. Временная смена succeeded12000→6000 меняет completion1→0.5 и goodput200→100; CPUlimit2→4 вдвое уменьшаетutil. Значения восстановлены до export, source matrix сравнивается с originals. Это проверка пересчёта artifact engine, не nativeExcel guarantee.

Сохранённый OOXML проверен:24formulas,2sheets,noerrorcells; CSV содержит3data rows/12columns и roundtrip подтверждён. Формат CSV экранирует заголовки с запятыми. Выявленная при visualQA ошибка SHAundefined из-за Windows separators исправлена нормализацией source keys и assert64hex. Обе renderPNG проверены визуально; источники, формулы, units и численные значения читаемы. Native Excel recalculation не проверялся.

Provenance хранит source/builder/input/output hashes, qa.json фиксирует проверки; контрольные строки не добавлены в deliverable. Scientific plotsPNG/SVG ещё предстоит собрать: таблица сама по себе не закрывает требование графиков. Нельзя считать три разныхallocation режима независимыми statistical repeats.

> [!exam]
> Почему не просто вставить completion100% константой? Формула сохраняет связь numerator/denominator и позволяет проверить смысл метрики при изменении inputs. Но исходные actuals должны остаться отдельными и восстановленными после тестовой perturbation.
