# ADR0010: исполняемый Linux runner и фактическая идентичность image

Статус: принято и проверено offline Docker + Kubernetes check Job,2026-10-21. Live online измерения — следующий этап.

Движок и генератор нагрузки исполняются одним Python3.12.14 процессом в Linux/amd64 image из конкретного base manifest. NumPy2.3.5/aiohttp3.14.5 и все транзитивные wheels имеют точные версии и SHA-256. BuildKit устанавливает их без сети из заранее загруженного cache. Отключены source builds и незафиксированные dependency resolutions. Dockerfile сверяет raw lock SHA с provenance; LF является частью артефакта. Первоначальный Windows CRLF mismatch пойман тестом. Сетевой PyPI build failure сохранён; offline сборка завершилась успешно.

EngineRuntime дополнен хешем реально установленных importable Python/native файлов, libc и настройкой BLAS. Пропавший RECORD-listed файл — ошибка. Distribution.files не используется для этой проверки, потому что Python3.12 фильтрует отсутствующие пути. Внешние console scripts не входят в import tree; image digest закрепляет остальную файловую систему. Runtime fingerprint не удостоверяет publisher signature и не измеряет физическое оборудование.

Kind archive import может выдавать synthetic repoDigest, который не является разрешаемым CRI reference. Перед Job требуется сверить Docker/containerd descriptor, config, rootfs и platform на всех узлах; затем создать digest alias реального descriptor и проверить CRI ImageStatus по ней. Mutable tag допустим как имя локального build input, но Job требует digest. Два реальных ErrImageNeverPull сохранены; ошибки исправлены регистрацией alias без ослабления проверки.

Отдельный renderer создаёт immutable ConfigMap, Job backoffLimit0 и, по явному флагу, PVC. Session directory устойчив между новыми Job; автоматического повторного new после crash нет. SA token/CA проецируются Kubernetes, исходники immutable, процесс10001, rootfs readonly, capabilities dropped. Local-path volume даёт Pod-level durability, не node-loss HA. Full controller recovery under Lease и обновляемый token проверяются отдельным E2E.

Проверки:138unit+110HTTP/strict0; затем3packaging testsPASS; pip offline cache verify, network-disabled image build, three-node digest attestation, actual Job exit0/UID10001/PVCBound. Это инфраструктурные доказательства, не сравнительные показатели BO.
