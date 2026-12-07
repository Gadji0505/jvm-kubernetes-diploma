# Техническая проверка перед защитой

Проверяемая основа: `main` на `65eb420c1cdf7c9b16cc0d0f7479a9c9487cf781`. Отдельная рабочая копия, без запуска новых серий и записи в Kubernetes. Изменения касаются изоляции тестовых данных и устойчивости тестового сценария; код сервиса, оптимизатора и экспериментальные данные не изменялись. Полные журналы сохранялись отдельно от рабочего дерева. Три изменения тестов в проверенной инженерной копии: `eda4c6146739c2ba27a00e0aba344c5b01671fa4`, `4d909181c8b89c94017f9023b3ccc491b2070d3d`, `ca0d18a7370f807b5e3707a3c7a2118b0d68b30e`.

[Полный архив журналов](2026-12-07-engineering-logs.zip). Имена логов ниже относятся к файлам внутри архива.

## Среда и команды

Linux amd64, Python 3.12.16, OpenJDK 21.0.13.1. Проектные зависимости NumPy 2.3.5, aiohttp 3.14.5 и их зависимости установлены в отдельное окружение с проверкой SHA-256 по `infra/optimizer/requirements-linux-amd64.txt`. Для тестов манифестов дополнительно установлен предусмотренный проектом набор из `infra/k8s/vpa/requirements-tools.txt`.

Команды из корня репозитория (Linux):

```bash
python3 -m venv .venv-check
.venv-check/bin/python -m pip install --require-hashes --only-binary=:all: \
  -r infra/optimizer/requirements-linux-amd64.txt
.venv-check/bin/python -m pip install -r infra/k8s/vpa/requirements-tools.txt
export PYTHONPATH=src/optimizer-engine:src/load-generator
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1
.venv-check/bin/python -m unittest discover -s tests/unit -v
.venv-check/bin/python -m unittest discover -s tests/integration -v
npx --yes --package pyright@1.1.407 pyright --pythonpath "$(command -v python3)" --project pyproject.toml
mvn -C -B --no-transfer-progress -f src/target-service/pom.xml verify
# После сборки, не перезаписывая исторический JSON smoke:
.venv-check/bin/python -c 'import json, shutil; from scripts.smoke_java import smoke; print(json.dumps(smoke(shutil.which("java")), indent=2))'
```

Команда Maven требует доступа к Maven Central (либо заранее заполненного кэша). В этой облачной среде для Java необходима настройка прокси; используемый Maven 3.9.9 проверен по опубликованной SHA-512. Для полной записи вывода применяется `set -o pipefail` и `2>&1 | tee <журнал>`, иначе `tee` может скрыть код ошибки исходной команды.

## Результаты текущей ревизии

<!-- RESULTS-START -->
- Строгий Pyright 1.1.407: 0 ошибок, 0 предупреждений, 0 информационных сообщений (`engineering-pyright.log`). После этого менялись только тесты, не исходники из области проверки Pyright.
- Два теста изоляции: 2/2 (`engineering-isolation.log`). Тест хеширования пакета больше не копирует внешние пути из RECORD. Тест продолжения WAL использует временную копию журнала, не блокирует исходный архивный файл. Принцип проверки «отсутствие записанных байтов останавливает аттестацию» сохранён.
- Сценарий отзыва принятой конфигурации после рестарта: 3 из 3 последовательных запусков прошли после исправления (`engineering-revocation-repeats.log`). Для этого сценария при ранжировании используется уменьшение ресурсов, чтобы шум задержки локального HTTP не менял проверяемую предпосылку. Проверки SLO, реальный HTTP и фактический откат сохранены. В исходном запуске p95 кандидата была 79,56 мс против 4,87 мс у базовой настройки; обе ниже лимита теста 500 мс, но вклад задержки в целевую функцию не дал кандидату пройти к этапу отзыва.
- Maven 3.9.9 с Eclipse Temurin JDK 21.0.13.1+2: `BUILD SUCCESS`, 25 тестов, 0 отказов, 0 ошибок, 0 пропусков (`engineering-java-jdk21.log`). Новая сборка executable JAR: SHA-256 `4deb8b10453974ac15c056703fc682a6957198defbcf1c30f81ee29bd637e696`.
- Smoke нового JAR на loopback: 32 успешных запроса, по 8 на CPU, ALLOCATION, MIXED и RETENTION; неправильный запрос вернул 400, подтверждены метрики Prometheus, параметры JVM и журнал G1 (`engineering-java-smoke-absolute.log`). Сенсор cgroup v2 сообщил об отсутствии доступных данных в этой среде, поэтому на этом запуске реальные OOM-события не проверялись.
- Unit из чистой среды без JAR: 378 тестов, 4 отказа, 55 ошибок (`engineering-unit-final.log`). 49 исключений связаны с отсутствием исходного JAR по историческому пути, остальные шесть исключений и четыре отказа связаны с зафиксированными историческими материалами или проверкой отпечатка исходников. С новой сборкой JAR полный запуск дал 378 тестов, 4 отказа, 12 ошибок (`engineering-unit-fresh-jar.log`): шесть ошибок `Running JAR differs`, две `Candidate source or actual runner runtime differs`, по одной для закреплённого host runtime, рецепта захвата, байтов файла intent и аудита кандидата; четыре отказа касаются SHA исходников закреплённого раннера прогрева. Текущий JAR не выдавался за исторический. Пока точные байты исторического JAR не восстановлены, успешное отклонение повреждённого входа в таком тесте не доказывает, что сработала именно проверка запланированного поля: выполнение могло раньше остановиться на несовпадении JAR.
- Первый полный HTTP-запуск с целыми зависимостями до исправления теста: 148 тестов, один отказ в сценарии отзыва после рестарта (`engineering-integration-locked.log`). Следующий полный запуск после первого исправления: 148 тестов, 1 отказ в тесте OOM после окна (`engineering-integration-final.log`): p95 198,19 мс против 3,48 мс, обе величины укладываются в SLO, однако кандидата не приняли по функции сравнения, и этап проверки OOM не был достигнут. Второе изменение задаёт ресурсную цель только для сценария OOM veto; исходный лимит SLO остаётся. Три целевых повтора прошли (`engineering-oom-veto-repeats.log`). Остальные вызовы фабрики сохраняют стандартную цель, тесты `tests/unit/test_domain.py` проходят 21/21 (`engineering-domain.log`) и по-прежнему проверяют взвешенную сумму CPU, памяти и задержки. Полный прогон после обоих изменений на `ca0d18a`: 148 тестов, 293,760 с, `OK` (`engineering-integration-narrow.log`).
<!-- RESULTS-END -->

Первый запуск с предустановленными пакетами: 378 unit-тестов, 62 ошибки; 148 integration-тестов, 57 ошибок. Основной общий сбой аттестации вызван не кодом проекта: предустановленный NumPy не содержит файл `numpy/_core/tests/_locales.py`, указанный в RECORD. Новый набор колёс с проверенными SHA устранил этот тип ошибки. В первом запуске с чистой средой список unit-тестов также показал три ошибки импорта `yaml`, устранённые установкой штатного набора VPA; этот промежуточный запуск не используется как итог раннера. Во всех запусках проверки целостности остались включены.

## Отдельное воспроизведение исторических проверок

| Проверка | Точная ревизия | Итог |
|---|---|---|
| Исполнитель прогрева, четыре проверки защитных условий и архив первого прогона | `4642f34e7611332774b351dcb0e6a791be63c5bc` | 5/5, `engineering-warmup-historical.log` |
| Исполнитель дополнительной CPU-серии, включая отпечаток и отказ при повреждении входа | `05e08dfce8e30cad7228d4d8b946c6c17252167a` | 7/7, `engineering-study-executor-historical.log` |
| Первый фактический слот дополнительной CPU-серии | `05e08dfce8e30cad7228d4d8b946c6c17252167a` | 3/3, `engineering-cpu-slot1-historical.log` |
| План timing-суффикса и журнал, включая сохранённый сбой слота 6 | `8c5ad620aed82632b575486459741030896a042d` | 3/3, `engineering-timing-historical.log` |
| План UTC-суффикса, включая предшествующий сбой и записанный server dry-run | `4af9e843001e40c8c1495c3864f37689595ca4fe` | 2/2, `engineering-utc-plan-historical.log` |
| Граница перезапуска после слота 18 | `b427b0d224db0cadafa6fca68c2f4bd9517eb31b` | 2/2, `engineering-utc-historical.log` |

Исторические команды выполнялись в независимых Git worktree с тем же Python-окружением, при `PYTHONPATH=src/optimizer-engine:src/load-generator:tests/unit`. Точки входа: `python -m unittest -v test_warmup_executor`, `python -m unittest -v test_study_executor`, `python -m unittest -v test_study_first_live`, `python -m unittest -v test_timing_suffix_plan test_timing_suffix`, `python -m unittest -v test_utc_suffix_plan` и `python -m unittest -v test_utc_restart` соответственно.

Для повторения проверки границы перезапуска из актуального дерева:

```bash
PYTHON_CHECK="$PWD/.venv-check/bin/python"
git worktree add --detach ../utc-replay b427b0d224db0cadafa6fca68c2f4bd9517eb31b
cd ../utc-replay
"$PYTHON_CHECK" - <<'PYCODE'
import hashlib, json
from pathlib import Path
seal = Path("docs/evidence/phase-7-cpu-followup-utc-suffix-execution-seal.json")
expected = json.loads(seal.read_bytes())["static"]["files_sha256"]
base = "docs/evidence/utc-projection-live-probe/"
for name in ("intent.json", "proof.json", "runtime-check.json", "supplementary/audit.json"):
    path = Path(base + name)
    data = path.read_bytes()
    restored = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    if hashlib.sha256(restored).hexdigest() != expected[base + name]:
        raise ValueError(f"Sealed checksum mismatch: {path}")
    if data != restored:
        path.write_bytes(restored)
PYCODE
PYTHONPATH=src/optimizer-engine:src/load-generator:tests/unit OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 \
  "$PYTHON_CHECK" -m unittest -v test_utc_restart
```

Переменные `OPENBLAS_NUM_THREADS=1` и `PYTHONDONTWRITEBYTECODE=1` задаются перед запуском. Для теста плана UTC-суффикса используются ревизия `4af9e84` и словарь `inputs_sha256` из `docs/evidence/phase-7-cpu-followup-utc-suffix-plan.json` вместо описи выполнения.

- Хеш дерева исходников для закреплённого раннера прогрева: `819e2b06d08eb592ee7f860b259a3760f9f18e99e18947400a139a4cecba426b`. Пересчёт по файлам Git совпал на `0a347bb`; на текущей ветке SHA другой: `902a1daaa42dd0eacf16f937e5d8cd74ca8ef04c064c72e054fc13d735ccb99d`.
- Контрольная сумма рецепта захвата CPU-слота 1 из исходной квитанции совпала с `fda2a95:analysis/study_telemetry.py`: `01e0fe7735c55b00ed4daa01b1ff86e71d1c761a9c3ba9b9e94e4ea1a79a32d7`. Современный рецепт UTC-проекции отличается.
- Для плана UTC-суффикса и UTC-перезапуска четыре файла в `docs/evidence/utc-projection-live-probe` (`intent.json`, `proof.json`, `runtime-check.json`, `supplementary/audit.json`) в отдельной исторической копии приведены к CRLF только после побайтовой проверки совпадения контрольной суммы с исходной описью. Пример: ожидаемый SHA-256 `intent.json` равен `40ea0aed7fba533f3ecc3780542e464d3004657d94dab1c9990ff2e9847cb58f`. В актуальном checkout нормализация LF даёт другой SHA, а пять файлов кода изменились после закреплённой ревизии. Старая опись CPU-серии фиксирует на хосте Windows AMD64 и Python 3.12.14, у раннера Linux x86_64 с glibc 2.36 и тот же Python. Точный отпечаток зависит также от байтов зависимостей и образа; одно совпадение номеров версий его не заменяет. Исходная опись и данные в основной ветке не редактировались.
- Некоторые тесты исторической идентичности обращаются к `src/target-service/target/target-service-0.1.0.jar` и требуют именно тот бинарник, который использовал стенд. Например, для CPU-слота 1 зафиксирован SHA-256 `7d6964c3e62e585d6f13e420704d324c2d5afcc980be3f99d3d70ac195ba4350`. Успешная новая сборка Java сама по себе не подтверждает совпадение этого SHA и не заменяет исторический JAR. Для остальных исторических сценариев применять соответствующий seal, зафиксированный исходный раннер и сверять архивы отдельно.

## Ограничения

Loopback-тесты проверяют протоколы и восстановление на синтетических метриках. Они не подтверждают фактическую скорость JVM, потребление ресурсов или экономию денег. Не выполнялись новые измерения на реальном кластере, повтор расширенной серии и Docker-проверки. Публикация результатов испытаний допустима только по итоговым строкам фактических журналов, не по историческому статусу README.
