---
tags: [code, containers, reproducibility, recovery]
aliases: [Linux runner, Wheel lock, Image digest]
status: kubernetes-check-tested
created: 2026-10-21
---

# Linux runner и идентичность образа

Связи: [[30_CLI_конфигурация_и_возобновление]], [[27_Замкнутый_контроллер_и_границы_пробы]], [[28_Service_и_причинность_измерения]], [[00_Главная_Карта_Диплома]].

> [!theory] Почему номера версии недостаточно
> Одинаковые NumPy2.3.5 на Windows и Linux содержат разные native binaries. Даже одинаковый Python source может исполняться с другой libc или BLAS. Продолжать одну историю следует только после проверки объявленной среды. Это всё ещё не делает два физических узла одинаковыми и не исключает шум соседей.

Для набора файлов с устойчивыми относительными именами вычисляется
$$H=\operatorname{SHA256}\left(\bigoplus_i [n_i,\,0,\,\operatorname{len}_{64}(b_i),\,b_i]\right).$$
Длина отделяет содержимое одного файла от другого; сортировка исключает случайный порядок обхода. Engine source и установленные зависимости имеют разные digest. У distribution дополнительно учитываются имя/версия.

## Цепочка сборки

```mermaid
flowchart TD
  A[Pinned Python amd64 manifest] --> D[Offline BuildKit RUN]
  B[11 wheels + SHA256 lock] --> C[Проверка raw lock SHA]
  C --> D
  D --> E[Immutable engine/loadgen image]
  E --> F[kind archive import]
  F --> G[Сверить descriptor / rootfs / config на 3 узлах]
  G --> H[Зарегистрировать digest alias и проверить CRI]
  H --> I[Nonroot readonly Job + PVC]
  I --> J[CLI check завершился 0]
```

`requirements-linux-amd64.txt` закрепляет прямые и транзитивные зависимости. `build-provenance.json` хранит wheel filenames/hashes, base digest и hash lockfile. pip работает с `--require-hashes --only-binary=:all: --no-index`; у RUN отключена сеть. Wheel cache не входит в финальный image, он доступен только через readonly build mount. Source distributions здесь запрещены: компилятор, headers и новые build dependencies иначе стали бы дополнительными переменными.

> [!code] Реальные файлы
> `infra/optimizer/Dockerfile` задаёт base, зависимости, UID10001 и exec entrypoint. `scripts/fetch_optimizer_wheels.ps1` загружает/проверяет lock; `-Offline` проверен на сохранённом cache. `scripts/load_optimizer_kind.py` ограничен собственными cluster/image, проверяет все3узла и создаёт digest alias. `scripts/render_optimizer_job.py` только рендерит JSON, не меняет кластер; его результат проверяется server dry-run.

## Какие ошибки реально пойманы

1. `Path.write_text` на Windows записал CRLF, тогда как hash был вычислен по LF string. Packaging test обнаружил несовпадение. Lock/provenance сохранены с LF, а Dockerfile проверяет фактические bytes до pip.
2. `Distribution.files` отфильтровал удалённый файл: тест удаления неожиданно не вызвал ошибку. Теперь runtime читает CSV RECORD непосредственно. Отсутствие учтённых source/native bytes останавливает запуск. Console scripts вне import root и `.pyc` исключены явно.
3. Два Job не стартовали с ErrImageNeverPull: сначала Docker index digest не имел зарегистрированного digest reference; затем synthetic `import-date@digest` из CRI report тоже не разрешался. Исправление — проверить content descriptor и зарегистрировать его alias на каждом узле. Переключение на mutable tag не потребовалось.

Исторические FAIL сохранены в `docs/evidence/phase-6-runner-*`. Успешный Job: `jvm-optimizer-check-6-4b-alias`; source SHA начинается `bafa03fa`, dependency SHA — `2fde2a1b`. Полные значения и actual containerID/imageID находятся в JSON evidence. Alias descriptor и reported runtime imageID могут различаться после archive import; соответствие проверяется через containerd descriptor/config/rootfs, а не предположением равенства строк.

## Что именно живёт на PVC

Новая Job получает отдельное имя, прежняя session сохраняет `/data/<session>`. Там будут config snapshot, model/trials/operations journals и request logs при реальном выполнении. Check ничего туда не записывает; Bound PVC подтверждает provisioning/mount, не recovery модели. Для recovery нужны физические журналы и тот же binding/runtime.

RWO означает ограничение attachment на уровне node, а не «только один Python writer». File lock и cooperative Lease продолжают действовать. Local-path не гарантирует сохранность после удаления kind node или диска. Нельзя удалять PVC для исправления несовпавшего fingerprint: это уничтожило бы evidence незавершённой операции.

> [!exam] Что доказывает успешный Job?
> Только запуск настоящего Linux image в Kubernetes, корректность config, его runtime identity и применённый security context: exit0, restart0, UID/GID10001, readonly rootfs, capabilities dropped и bound volume. Offline check не обращается к Prometheus/API и не генерирует нагрузку; успешный online цикл и поведение при аварии доказываются отдельно.

> [!exam] Хеш означает безопасность и воспроизводимость результата?
> Он проверяет идентичность выбранных bytes относительно доверенного исходного артефакта. Сам по себе хеш не аутентифицирует издателя, не проверяет уязвимости, не закрепляет load/noisy neighbors и не гарантирует одинаковые latency. Для научного результата нужны raw measurements, одинаковый протокол, независимые повторы и статистика.

Проверка текущего кода:138unit+110HTTP strict0, затем3packaging testsPASS; actual offline build/cache verification/3node import/JobcheckPASS. Полный live controller E2E и проверка OOM-сигналов остаются открыты.
