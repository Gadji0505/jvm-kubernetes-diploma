# Генератор нагрузки

Open-loop HTTP генератор для `/work` целевого Java-сервиса. Поддерживает deterministic и Poisson arrivals, piecewise-linear intensity, CPU/allocation/mixed/retention profiles, ограничение concurrency и total timeout.

Из корня проекта после запуска Java-сервиса:

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
.\scripts\load.ps1 -Scenario 'src/load-generator/scenarios/steady.json' -RawLog 'artifacts/runtime/steady-001.jsonl' -Url 'http://127.0.0.1:8080' -Concurrency 32
```

Если Python не в PATH, передать `-PythonExecutable '<абсолютный путь к python.exe>'`. Зависимости перечислены в корневом pyproject.toml. Скрипт поддерживает локальную установку зависимостей `.tools/python`; глобальное окружение не требуется менять. Повторное использование существующего raw log запрещено, чтобы не затереть доказательства.

Сценарии: steady, step, burst, ramp, recovery. Их параметры являются исходным экспериментальным дизайном, а не измеренными пределами сервиса. В recovery retained FIFO сохраняется; уменьшается поток запросов. Для освобождения retained state используйте DELETE /retained между испытаниями после drain и отразите действие в протоколе.

Выходы: полный JSONL каждого arrival и `.summary.json`. В сводке отдельно представлены warmup и measurement, пропуски, ошибки, p95/p99, goodput и времена offered/drain. Ошибки HTTP и timeout входят в failed. Dropped arrivals учитываются при completion fraction. Не интерпретируйте offered RPS как actual start или successful RPS.

Функциональная проверка на настоящем JAR: `python 'scripts/smoke_java.py' --load-generator`. Smoke запускает и завершает собственный Java-процесс, а результаты и raw log сохраняет в docs/evidence.
