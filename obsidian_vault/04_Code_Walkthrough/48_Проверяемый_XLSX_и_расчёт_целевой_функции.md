---
tags: [experiments, spreadsheet, objective, reproducibility, code]
aliases: [Почему формула Excel должна совпадать с Python]
status: artifact-recalculation-and-visual-verified
created: 2026-10-21
---

# Проверяемый XLSX и расчёт целевой функции

Связи: [[47_Физический_static_и_неизменная_конфигурация]], [[44_Durable_direct_поиск_и_физический_бюджет]], [[45_Конфигурация_direct_и_общий_CLI]], [[07_GP_и_гибридный_поиск]].

## Что находится в файле

`outputs/01a153c8-9e66-71a2-b8f2-5b5701751e73/static-functional.xlsx` содержит только проверенную static-сессию:6реальных окон, исходные ресурсы/latency/counts/coverage/OOM/restarts/keep и отдельно прозрачный расчёт J. Незавершённая random-сессия не подставляется в таблицу. Это описательный functional trace, а не сравнительная статистика методов.

Лист «Данные» хранит одну строку на физическое окно и одну величину на колонку. UTC timestamps представлены sortable spreadsheet dates, значения числовые, единицы находятся в заголовках. Источник указан рядом с таблицей. Лист «Расчёт» читает исходные observations и записанные веса из configuration.json, показывает отдельные CPU/RAM/latency contributions, сумму и разницу с J в журнале. Результаты сверки не управляют вычислением самой функции.

> [!theory]
> Электронная таблица — дополнительное представление проверенных данных. Красивый файл и текст формулы не доказывают корректность вычислений: необходимы пересчёт, сравнение с независимым источником и проверка изменения входов. Формула должна сохранять смысл единиц и нормировок исходной модели.

$$J=w_C\frac{C_{req}}{C_0}+w_M\frac{M_{req}}{M_0}+w_L\frac{L_{95}}{L_0}.$$

Для static: $w_C=w_M=0.4$, $w_L=0.2$, $C_0=1000m$, $M_0=1024MiB$, $L_0=200ms$. При requests400m/448MiB:

$$J_C=0.16,\quad J_M=0.175,\quad J_L=0.001L_{95}.$$

CPU request — резервирование/вес, а не usage или CPU limit. Workbook не заменяет это значение фактическим потреблением и не называет снижение J денежной экономией.

## Формулы и привязки

| Ячейка листа «Расчёт» | Формула / назначение |
|---|---|
|B9:G9|Записанные weights и baseline denominators|
|B14|`='Данные'!H5*$B$9/$C$9` — CPU contribution|
|C14|`='Данные'!J5*$D$9/$E$9` — RAM contribution|
|D14|`='Данные'!D5*$F$9/$G$9` — latency contribution|
|E14|`=SUM(B14:D14)` — сумма трёх вкладов|
|F14|Ссылка на original J в источнике|
|G14|`=E14-F14` — независимая сверка|
|H14|Да/Нет по абсолютному допуску B24=1e-12|

Формулы заполнены до строки19, относительные ссылки сдвигают observation, абсолютные сохраняют общие weights/denominators. Нет blanket IFERROR(...,0), скрывающего сломанные ссылки. Проверка формул не подменена заранее записанными PASS значениями.

```mermaid
flowchart LR
    R[Verified raw audit and recorded configuration] --> D[Typed observations]
    D --> C[CPU RAM latency formula contributions]
    C --> J[Calculated J]
    D --> O[Original logged J]
    J --> A[Difference and tolerance check]
    O --> A
```

> [!code]
> `artifacts/spreadsheets/static-functional/build.mjs` использует bundled @oai/artifact-tool, создаёт2листа, пересчитывает workbook и сравнивает все6J с actual verified records. Затем временно увеличивает CPU weight на0.1: ожидаемая прибавка $0.1(400/1000)=0.04$ подтверждена. Raw source values не изменяются; weight возвращается к0.4 до финального пересчёта/export. API error scan нашёл0ошибок, обе страницы отрисованы и просмотрены.

После export отдельно прочитан OOXML ZIP:2нужных листа, настоящая формула SUM(B14:D14), шесть cached J совпадают с проверенной сессией. У source table закреплены4header rows и Trial column. Это проверка artifact calculation engine и сохранённого файла; Microsoft Excel application не запускался. Нативные What-If Data Tables/макросы/итеративные расчёты не используются.

> [!exam]
> **Изменение веса в XLSX изменит работу optimizer?** Нет. Файл анализирует экспортированные результаты. Исполняемая конфигурация кампании immutable и сохраняется отдельно; её изменение требует новой совместимой сессии. Сверка покажет расхождение с original J, если изменить аналитические веса.

> [!exam]
> **Можно усреднить шесть p95 и назвать это общим p95 всех запросов?** Нет. Квантиль объединённой выборки нужно считать по объединённым raw latency samples с нужной популяцией. Workbook показывает отдельные оконные p95 и их min/max, сохраняя исходную гранулярность.
