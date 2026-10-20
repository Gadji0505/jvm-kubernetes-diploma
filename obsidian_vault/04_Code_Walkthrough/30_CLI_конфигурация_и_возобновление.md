---
tags: [cli, configuration, recovery, fingerprint, signals]
aliases: [RunConfiguration, New resume recover]
status: subprocess-tested
created: 2026-10-21
---
# CLI, конфигурация и возобновление

Связи: [[29_Ограниченный_шаг_и_фиксированные_оси]], [[28_Service_и_причинность_измерения]], [[27_Замкнутый_контроллер_и_границы_пробы]], [[26_Журнал_решений_контроллера]], [[00_Главная_Карта_Диплома]].

> [!theory]
> Перезапуск программы не должен превращать старую историю в новую. Нам нужно знать, с какой конфигурацией, кодом и зависимостями получены измерения, какие попытки уже израсходованы и что осталось применено в Kubernetes.

## Что вводит пользователь

`infra/optimizer/example.json` задаёт workload/Service, прямые origins, SearchSpace, baseline/ChangeLimits, программу трафика и численные/measurement policies. Credentials в JSON не записываются. CLI читает projected token/CA либо явно переданные пути; токен не включается в fingerprint и может ротироваться.

`configuration.py::RunConfiguration` — неизменяемый набор typed dataclasses. Закрытый `_CONSTRUCTORS` registry содержит только перечисленные классы нашего кода. Пользователь не может добавить JSON поле с Python module/class и получить его выполнение.

> [!code]
> `_decode` проверяет exact fields/types, Literal enums, массивы для tuple и рекурсивные dataclasses. `_pairs` отвергает повторные JSON keys. `_nonfinite` запрещает NaN/Infinity. Parser ограничивает размер1MiB и переводит overflow/nesting errors в ValueError до обращения к кластеру.

Важный пойманный тестом случай: dataclass объявляет timeout как float, но default в source равен integer1. Если явный JSON1 превращается в1.0, а implicit default остаётся1, повторное чтение меняет canonical bytes. Теперь defaults проходят тот же decoder, что и explicit fields. Проверен точный roundtrip fingerprint, а не только Python equality, где `1 == 1.0`.

Root validation связывает компоненты: namespace Service/workload совпадает, origin соответствует Service protocol/port, baseline лежит на глобальной сетке, warmup/window достаточны, expected requests не ниже minimum count. Prometheus warnings нельзя разрешить как валидное optimizer observation. Это offline проверки; существование объектов и фактическая готовность проверяются позднее через API.

## Что делает каждая команда

| Mode | Изменения файлов/инфраструктуры |
|---|---|
| check | Читает JSON/source identity; не создаёт state и не вызывает сеть |
| new | Требует пустой state dir, сохраняет policy, создаёт journals и выполняет ограниченный schedule |
| resume | Проверяет прежнюю policy/runtime, разрешает pending и выполняет оставшийся budget |
| recover | Только разрешает pending/reconciles safe state; новой нагрузки не запускает |

Точные команды приведены в `infra/optimizer/README.md`. Внутри Pod используются обычные Kubernetes DNS и ServiceAccount mount. Локальный proxy mode существует только с явным opt-in для protocol tests и не является Service benchmark.

## Бюджет одной campaign

$$N_{remaining}=N_{declared}-N_{recorded},$$

где recorded включает baseline, interrupted и unapplied attempts. Recovery pending выполняется прежде вычисления остатка: proposal, успевший сохраниться до BEGIN, также получает явную запись и не выпадает из учёта.

Если после трёх попыток выполнить resume с total budget5, новых попыток будет две. Повторный resume без нового budget не создаёт ещё пять окон. Полный schedule хранится в CLI events; выполненный prefix контекстов нельзя переписать другим RPS. Recovery-only не требует schedule и не увеличивает число попыток за счёт новой нагрузки.

Это учёт **записанных попыток**, а не обещание, что все они получили валидные метрики. Для исследования надо отдельно считать applied windows, observations, SLO violations и infrastructure failures.

## Порядок записи и открытия

```mermaid
sequenceDiagram
    participant U as CLI
    participant F as State files
    participant C as Controller
    participant K as Kubernetes
    U->>U: Strict JSON + runtime identity
    U->>F: Проверить mode/state и взять OS locks
    U->>F: New: exclusive policy snapshot + fsync
    U->>F: Resume: saved policy и pinned binding
    U->>C: run без новых trials для recovery
    C->>K: Lease, actual safe state, pending finalize
    U->>U: Проверить remaining budget и prefix
    U->>C: run только оставшийся schedule
    C->>F: Новые measurements / tell/fail / terminal
    U->>F: CLI session result
```

`cli.py::execute` владеет opened clients/journals через ExitStack и async contexts. Все они закрываются и при исключении. Потерянный model/controller journal после уже начатого исполнения не заменяется пустым файлом. Bootstrap prefix без proposal/actor events допускает достроить initialization после остановки до первого действия.

## Идентичность кода и окружения

`runtime.py::EngineRuntime` записывает реальные Python version, OS/machine, NumPy/aiohttp versions и SHA-256 source tree двух пакетов. Пути не входят, relative names и bytes входят. Перенос папки не должен менять digest, изменение source должно. Оба свойства проверены настоящими subprocess, а не подменённым hash function.

$$H_{engine}=SHA256\left(\bigoplus_f name_f\Vert0\Vert len(bytes_f)\Vert bytes_f\right).$$

Digest фиксируется один раз на startup. Уже загруженный код не становится новым от того, что редактор позже изменил файл. Container image/wheel provenance добавляется отдельно при packaging; source digest не выдаётся за hash всех native библиотек или hardware identity.

## SIGTERM и hard exit

> [!code]
> `StopSignals` сохраняет/restores прежние handlers. Callback только вызывает `loop.call_soon_threadsafe(stop.set)`. Сеть, journal I/O и rollback выполняет обычный controller, а не signal handler.

При graceful stop отменённый load writer сохраняет interrupted JSONL с flush/fsync. Controller завершает bounded recovery перед Lease release. При hard exit такой cleanup невозможен; OS снимает file locks, а remote durable intent остаётся. Новый процесс ждёт безопасного истечения старого Lease по локальным наблюдениям, затем возвращает previous actual config либо завершает сохранённый accept.

В process test SIGTERM доставлен настоящему child interpreter после начала HTTP warmup. Для Windows используется child-thread raise_signal, потому что TerminateProcess является жёстким завершением. Отдельный hard-exit test действительно убивает child, запускает новый CLI process и восстанавливает interrupted trial с новым Lease. Linux container OS signal остаётся отдельной live проверкой.

## Лимит ошибок и явный повторный запуск

Failure budget не должен запрещать `recover`: восстановление безопасного состояния не является новой exploration. Но обычный restart также не должен бесконечно обнулять счётчик отказов.

`--reset-failure-budget` создаёт durable marker только под Lease и после actual safe verification. Данные модели сохраняются; старые baseline certificates не разрешают новую exploration до fresh calibration. Если Prometheus по-прежнему неисправен, baseline снова завершится ошибкой, а score не будет придуман.

> [!exam]
> Почему нельзя при resume просто прочитать Service и построить новый binding? Он мог быть удалён или пересоздан во время аварии. Старый public descriptor нужен для восстановления ранее начатой пробы и проверки прежнего UID; новый UID нельзя молча объявить продолжением старой campaign.

> [!exam]
> Почему нельзя при перезапуске считать budget заново? Тогда одинаковое число CLI запусков давало бы разное число физических попыток и нарушало сравнение алгоритмов. Бюджет связан с сохранённой историей, а не PID процесса.

> [!exam]
> Что доказывает `configuration_valid`? Только offline schema/cross-component validation. Оно не доказывает доступность API, корректность credentials, Service routing, SLO или превосходство оптимизатора.

## Evidence

`test_configuration.py`: typed roundtrip, unknown/duplicate/type/enum rejection, nonfinite/overflow/depth limits и source fingerprint. `test_cli_http.py`: настоящий check/new/resume/recover, Unicode paths, no overwrite, schedule budget, SIGTERM и hard exit. Controller HTTP test дополнительно проверяет persisted failure stop, recover-only и fresh baseline после reset при сохранённом GP learning.

Полный regression137unit+110HTTP/strict0; затем parser edge-case7tests и subprocess3tests повторноPASS после обработки numeric overflow. Live in-cluster Linux runner и сравнительные результаты ещё не получены этим этапом.
