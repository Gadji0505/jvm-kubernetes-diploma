---
tags: [java, code, workload, concurrency, metrics]
aliases: [Читаем WorkloadService и RetentionStore]
status: source-reviewed
created: 2026-10-21
---

# Построчный разбор Java нагрузки

Связи: [[11_Java_сервис_и_метрики]], [[10_Профили_нагрузки_и_флаги]], [[38_G1_ZGC_JIT_и_честный_прогрев]], [[12_Open_loop_и_измерение_задержек]], [[37_Prometheus_outage_и_лимит_ошибок]].

Все имена и номера ниже сверены с `src/target-service/src/main/java/ru/shurpaev/diploma/WorkloadService.java` при Git checkpoint584293d. Это карта семантических строк; imports и пустые строки не требуют отдельной интерпретации. Изменение исходника потребует обновить номера. Fingerprint9f0ad38e из online session относится к Python engine/load generator; его нельзя выдавать за hash Java исходника.

## Поля и конструкторы: строки16–51

| Строки | Что написано | Зачем это нужно |
|---|---|---|
|16–17|`@Service`, `final class`|Spring создаёт сервис; поведение не переопределяется наследованием|
|18–20|limits, retained, permits|Отдельно хранятся допустимые параметры, удержанные массивы и admission limit|
|21|AtomicInteger inflight|Счётчик принятых и ещё не завершённых вызовов меняется атомарно|
|22–25|Counters и EnumMap timers|Отказы/созданные bytes считаются отдельно от успешных completions; duration разделяется по profile|
|26|MeterRegistry|Реестр нужен также для начала Timer.Sample внутри process|
|27|volatile lastAllocation|Последний опубликованный массив наблюдаем извне текущего вычисления; это одна ссылка, а не история всех блоков|
|29–32|public constructor|Spring внедряет limits и registry; capacity MiB переводится в bytes через long|
|34–38|второй constructor|Позволяет передать конкретный RetentionStore; создаёт Semaphore с настроенной ёмкостью|
|39–42|метрики|Counter rejected/allocated и gauges inflight/retained регистрируются в одном registry|
|43–50|цикл по enum|Для каждого из четырёх профилей создаются counter и timer с ограниченным набором label values|
|46–48|histogram + boundaries|Timer публикует histogram с заданными границами длительности; это ещё не HTTP client latency|

Параметр fairness у Semaphore не превращает немедленный `tryAcquire()` в очередь HTTP. При отсутствии permit вызов сразу отклоняется. Корректнее описывать контракт admission control, не обещая FIFO для запросов. Дополнительное ожидание может существовать до вызова метода в web server. Семантика untimed tryAcquire проверена по [Semaphore Java21 API](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/Semaphore.html).

## Вход в process: строки53–66

`request.validate(limits)` идёт перед захватом permit. Неправильные параметры отклоняются без создания рабочей нагрузки. Отдельный `WorkRequest.validate` проверяет диапазоны, ненулевой profile, положительный blockKib, ограничение retainKib≤allocationKib и допустимость retain только для RETENTION.

Строки55–58 пытаются захватить permit. При отказе увеличивается rejected и выбрасывается CapacityExceededException; exception mapping находится в ApiErrors. Ни inflight, ни workload timer ещё не начаты. Поэтому серверный workload timer не содержит длительности всех HTTP429 и400 responses.

После успеха строка59 увеличивает inflight, строка60 начинает sample, строка61 открывает try/finally. Далее:

- Строка62: CPU profile получает allocationBytes0, остальные переводят KiB в bytes с multiplyExact;
- Строка63: ALLOCATION получает cpuIterations0, остальные используют запрошенное значение;
- Строка64: только RETENTION получает retainRemaining; другие профили не удерживают блоки через store;
- Строка65: checksum начинается с seed;
- Строка66: remaining хранит ещё не выделенный payload.

CPU profile всё равно требует валидных входных параметров, даже когда allocationKib не используется в рабочем цикле. RETENTION одновременно может выполнять CPU iterations; название профиля не означает автоматическое отключение CPU loop. MIXED выполняет allocation и CPU, сохраняя только lastAllocation.

## Allocation loop: строки67–85

На каждом проходе размер $b_i$ ограничен blockKib и remaining. Пока нужен retention, дополнительно применяется retainRemaining и capacity store. Это позволяет не сохранить больше запрошенного retained payload и не передать store блок больше его ёмкости.

Пусть $A$ — запрошенные allocation bytes. При успешном завершении:

$$r_0=A,\quad 0<b_i\le r_i,\quad r_{i+1}=r_i-b_i,\quad\sum_i b_i=A.$$

Для CPU profile $A=0$, цикл пропускается. Доказательство завершения опирается на положительный blockKib и capacity, проверенные контрактами. Размеры блоков уменьшают remaining; при нормальном исполнении нет пути с нулевым размером и неизменным remaining.

Строка73 создаёт реальный `byte[]`. В74–77 запись через64bytes и изменение checksum делают работу с содержимым наблюдаемой; это не эквивалент чтению каждой ячейки CPU loop и не счётчик всех memory accesses. Инициализация Java массива и накладные расходы объекта существуют отдельно.

Строка78 публикует последний блок через volatile. В79–82 часть блоков передаётся store; retainRemaining уменьшается ровно на добавленный payload, а не на суммарный heap footprint. Строка83 увеличивает allocated counter по payload bytes,84 уменьшает remaining. Этот counter не считает HTTP buffers, Spring objects, заголовки массивов, JIT code и другие аллокации JVM.

> [!code]
> `lastAllocation` и `RetentionStore` — два разных корня достижимости. Очистка store без сброса поля оставила бы последний блок достижимым; поэтому `clearRetained()` обнуляет поле и очищает store. При конкурентных запросах между этими действиями может появиться новый block. Метод не объявляет глобальную паузу нагрузки и не гарантирует мгновенный нулевой live set.

## CPU, result и finally: строки86–108

CPU loop выполняет заданное число итераций зависимых сдвигов/XOR/addition над long. `>>>` сдвигает с заполнением нулями. Переполнение long здесь является частью детерминированного вычисления, а не размером ресурса; checksum включён в результат. Число iterations нельзя переводить в фиксированное число наносекунд: оно зависит от JIT, CPU и конкуренции.

Completed counter увеличивается после успешных циклов, до формирования/отправки HTTP response. Поэтому completed не доказывает доставку ответа клиенту. WorkResult содержит профиль, payload bytes, iterations, snapshot retained bytes и checksum. Синхронизированный снимок store может включать вклад других запросов; это не число bytes, удержанных только данным запросом.

В finally прекращается timer, уменьшается inflight и освобождается permit. Это выполняется и при исключении внутри рабочего блока. Отказ после частично выполненных allocation уже мог увеличить allocated counter, не увеличив completed. Из этого не следует порча counter: он отражает выполненную работу, а completed — успешное достижение конца вычислений. Timer не включает весь сетевой путь до клиента.

## RetentionStore: карта всех методов

`capacityBytes` задаёт положительный предел payload bytes. Constructor отклоняет неположительную capacity. Deque хранит ссылки на byte[]; bytes учитывает сумму их длин. `add`, `bytes`, `clear` synchronized, поэтому изменения очереди и учёта защищены одним монитором.

`add` сначала отклоняет блок больше capacity. Затем while удаляет самые старые блоки, пока новый помещается, добавляет новый в конец и обновляет bytes. Это FIFO eviction, а не бессрочная утечка. Каждый удаляемый блок ранее входил в deque; при исходном инварианте $B\le C$ и новом $b\le C$ цикл может освободить достаточное место:

$$B=\sum_{a\in deque}|a|,\qquad 0\le B\le C.$$

`bytes()` возвращает согласованный snapshot. `clear()` возвращает прежнее число payload bytes, удаляет ссылки и обнуляет учёт. Возвращённое число не означает немедленное уменьшение RSS на столько же. Сам store не клонирует массивы; вызывающий код передаёт ссылку и в текущем workload больше не изменяет содержимое после публикации.

> [!theory]
> Retained payload, Java heap used и cgroup memory.current измеряют разные уровни. Массивы добавляют заголовки и alignment; контейнер учитывает также native memory и другие charged pages. Равенство этих величин не является инвариантом программы.

## Упражнения по нашему functional profile

В `infra/optimizer/functional.json`: MIXED, allocation1024KiB, block64KiB, CPU10000iterations,20RPS,40s warmup и60s measure. При успешном вызове создаётся16payload blocks, суммарно1MiB; retain store от него не растёт. Номинальный payload rate20MiB/s — вычисление из входа, а не замена измеренного total JVM allocation rate.

Для измерительного окна60s получается1200предлагаемых вызовов,1,258,291,200payload bytes при полном успешном выполнении и12,000,000CPU iterations. Эти числа описывают контракт нагрузки; время CPU и потребление RSS из них не следуют. Raw trial6 действительно содержит1200successful measured HTTP records, но Prometheus outage не позволил объявить полноценное optimizer measurement.

Контрольный вопрос: retainKib96 при allocation160KiB, block64KiB и достаточной capacity. Ответ: создаются блоки64,32,64KiB; первые два удерживаются, третий остаётся lastAllocation. Суммарный payload160KiB; store96KiB; достижимый payload после одного запроса может быть160KiB, даже если retained gauge показывает96KiB. С concurrent calls и eviction картина меняется.

> [!exam]
> **Сервис имитирует настоящее бизнес-приложение?** Он выполняет реальную ограниченную allocation/CPU/retention работу и даёт управляемые контексты для эксперимента. Он не доказывает переносимость найденных параметров на базу данных или произвольный production сервис. На защите нужно показать как реальность физической нагрузки, так и границы её репрезентативности.

> [!exam]
> **Почему server duration меньше client duration?** Серверный sample охватывает process после admission; клиент дополнительно видит транспорт, часть очередей и получение ответа. Сравнивать их следует на согласованном окне и идентичности, сохраняя различие определений.
