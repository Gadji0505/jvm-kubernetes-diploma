# Продолжение CPU-серии после перезапуска среды

После слота №2 поменялись контейнеры в прежних Pods и байты зависимостей Windows-хоста. [Исходная диагностика](evidence/phase-7-cpu-followup-resume-2026-11-08.json) связывает префикс WAL и исходный seal. Новый контроллер находится в `recovery/` вне 117 файлов исходного seal. Он сверяет полный рецепт и допускает конкретный зафиксированный новый отпечаток host-зависимостей. Версии, исходники, протокол, bundle, идентичность runner и расписание сохраняются. Новая аттестация действует после 21-й записи WAL.

`seal` проверяет предыдущие цепочки, место, исходный Job, отсутствие объектов будущих слотов, pinned runner на трёх узлах и актуальную maintenance-когорту. Файл публикуется до измерения. `run` проверяет эти условия заново на границе, затем выполняет штатные 192→128 MiB, Job и аудит. Если Job жив после таймаута наблюдения, следующий `run` наблюдает тот же UID. Для неопределённого создания предусмотрен `reconcile` со штатной проверкой; для ошибки инициализации или данных требуется отдельная диагностика.

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:PYTHONPATH = '.tools/python;src/optimizer-engine;src/load-generator'
$studyPython = 'C:/Users/User/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
$dockerData = "$env:LOCALAPPDATA/Docker/wsl/disk/docker_data.vhdx"
& $studyPython -m recovery.cpu_followup seal --docker-storage $dockerData
& $studyPython -m recovery.cpu_followup run --docker-storage $dockerData --observe-seconds 1200
```

Публикация seal выполняется один раз. Его SHA-256 записывается в `continuation-binding.json` каждого нового слота. При изменении среды или когорты после публикации проверка остановит запуск до создания Job. Прогоны по этому контракту учитываются по исходному протоколу с дополнительным признаком смены среды. Полный первый блок и анализ чувствительности без первого блока следует показать раздельно, потому что граница проходит внутри блока. Оба представления сохраняют фактические результаты и учитывают малое число блоков.
