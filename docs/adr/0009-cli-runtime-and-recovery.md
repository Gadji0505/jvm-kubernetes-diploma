# ADR 0009: JSON CLI, campaign budget и startup identity

Дата: 2026-10-21. Статус: runnable check/new/resume/recover, real subprocess HTTP/termination tests PASS; in-cluster runner packaging/live online E2E ещё открыты.

CLI использует RunConfiguration schema1 и закрытый registry локальных dataclasses. JSON не может выбрать модуль, executable или класс. Field hints проверяются рекурсивно, неизвестные/повторные ключи и implicit string/bool/integer coercion запрещены. Dataclass defaults нормализуются тем же decoder, обеспечивая стабильный canonical JSON. Конфигурация ограничена1MiB, numeric overflow/nonfinite и excessive nesting считаются validation error.

Новая campaign требует пустой state directory и сохраняет normalized configuration через exclusive write/flush/fsync. Затем открываются real hash-chain/process-lock journals. Resume сверяет исходную policy; исходный public binding берётся из ledger descriptor (schema4 после ADR0011) до чтения потенциально исчезнувшего Service. Потеря controller/model history после начатых попыток не заменяется новым пустым состоянием. Допустим только bootstrap prefix, в котором ещё не было model proposal или actor событий.

Бюджет CLI — общее число записанных попыток, включая calibration/interrupted/unapplied. Pending recovery выполняется прежде расчёта остатка. Already-recorded prefix load contexts должен совпасть с schedule; resume без аргументов использует сохранённый schedule. Recovery-only не создаёт новых измерений.

EngineRuntime фиксирует startup interpreter/platform/machine, реальные NumPy/aiohttp versions и source tree SHA-256. Пути исключены из digest, source bytes и relative package names включены. Snapshot кэшируется на процесс: редактирование файлов не переписывает идентичность уже загруженного кода. Binding не разрешает молча продолжить campaign под другим runtime.

Portable signal callback только выставляет asyncio event. Product controller отвечает за cancellation/rollback и Lease. CLI tests используют настоящий subprocess: hard exit снимает OS file locks, новый процесс ожидает прежний Lease и разрешает interrupted trial без нового measurement. Windows SIGTERM callback проверяется через настоящий raise_signal из child-thread после начала HTTP traffic; Linux container OS signal отдельно проверяется в live runner.

Persisted failure stop не должен блокировать recovery-only. Explicit reset marker сохраняется под Lease после safe state verification; он не удаляет GP history, но делает прежний baseline certificate недостаточным для новой exploration. Следующая проба — fresh baseline calibration. Default Lease acquire timeout90s позволяет новому процессу наблюдать истечение default60s Lease после hard exit.

Ошибки transport/model/metrics не превращаются в score. CLI печатает machine-readable status/exit code; credential contents не включаются в descriptor. Image/wheel hashes и реальный запуск внутри Kubernetes относятся к следующему packaging/E2E шагу.
