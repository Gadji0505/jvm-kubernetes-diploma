---
tags: [kubernetes, jvm, rollout, promotion, rollback, walkthrough]
aliases: [Изменение heap в Kubernetes]
status: live-rollout-verified
created: 2026-10-19
---
# Rollout JVM и закрепление ресурсов

Связи: [[20_Durable_intent_и_восстановление_группы]], [[19_Lease_CAS_и_реальный_resize]], [[10_Профили_нагрузки_и_флаги]], [[14_Процесс_JVM_и_испытание]], [[05_Вопросы_защиты]].

> [!theory]
> Requests/limits контейнера и heap работающей JVM — разные уровни управления. Pod resize не меняет переданные при запуске Xms/Xmx. Для них наш актуатор меняет template, Kubernetes заменяет Pod, а новый JVM process получает новые flags. Это создаёт задержку, перезапуски и новый прогрев, которые необходимо учитывать в исследовании.

## Почему нужен отдельный rollout intent

In-place accepted state может отличаться от шаблона. Например, template содержит CPU request=500m, а работающие Pod после принятого resize имеют 600m. Если следующий heap trial неудачен, безопасный previous config — 600m. Простое возвращение старого template с 500m потеряло бы принятое изменение.

RolloutIntent хранит три spec:

- baseline_spec — прочитанный прежний spec для аудита и защиты от внешних изменений;
- candidate_spec — новый канонический шаблон;
- rollback_spec — прежний spec с фактическими previous heap/resources.

Значение previous берётся из настоящего готового cohort через configuration_of. Поля spec не выдумываются и не восстанавливаются по устаревшим Helm defaults.

```mermaid
sequenceDiagram
    participant C as Controller
    participant A as RolloutActuator
    participant K as Kubernetes API
    participant J as New JVM cohort
    C->>A: candidate Configuration
    A->>K: Read actual configuration and current spec
    A->>K: Dry-run candidate and rollback spec
    A->>A: Fsync rollout intent
    A->>K: Atomic UID/RV PATCH intent plus spec minus resource-intent
    K->>J: Deployment rollout
    A->>J: Verify heap and applied resources
    A->>K: Persist applied cohort
    C->>A: Accept or rollback after real measurement
    A->>K: Accepted intent or previous actual config
```

## Канонизация Quantity и dry-run

CPU `1000m` и `1` эквивалентны, как память `1073741824` и `1Gi`. Хеш строкового JSON до нормализации мог бы ошибочно трактовать их как чужое изменение после записи.

Используется server-side dry-run:

$$S_{canonical}=API_{dryRun=All}(S_{requested}),\qquad h=SHA256(canonicalJSON(S_{canonical})).$$

Dry-run проверяет объект Deployment, defaulting и admission этого запроса, но не создаёт будущие Pod. Поэтому он не доказывает, что все реплики смогут пройти ResourceQuota или стать Ready. Нужна настоящая стадия rollout и наблюдение после неё.

> [!code]
> `KubernetesClient.preview_patch` использует обычные UID/resourceVersion tests и query parameter dryRun=All; bypass TLS/redirect validation отсутствует. Канонические spec берутся из ответа сервера. Актуатор не записывает spec до сохранения durable intent. Неизвестный исход самого настоящего write проверяется read-back.

## Передача между актуаторами

Resource intent архивируется внутри rollout intent и удаляется из активной аннотации в том же PATCH, что меняет template. Иначе его старый fingerprint не совпал бы с новым spec и сломал восстановление. После rollback предыдущий архив не становится активным: шаблон уже содержит фактическую безопасную конфигурацию.

Одна Lease предоставляет общий operation_lock для InPlaceActuator и RolloutActuator. Pending operation одного вида блокирует другой. Для recovery после completed rollout при наличии более нового resource-intent выбирается InPlaceActuator. Это сохраняет порядок причинно связанных конфигураций.

## Разбор rollout.py

| Символ | Роль |
|---|---|
| heap_options | Разбирает JVM whitespace/quotes; сохраняет raw non-heap tokens; меняет Xms/Xmx без shell evaluation |
| configured_spec | Копирует исходный spec; меняет только target env/resources; сохраняет image, replicas, strategy и прочие поля |
| RolloutPolicy | Явные timeout/poll/native reserve |
| RolloutIntent | Проверяемая схема, configs, specs, архив intent и process cohorts |
| RolloutSample | Временная точка ready/updated/available; пропущенный API counter остаётся None |
| _guard | VPA interlock и подтверждённая Lease; наличие resize API не требуется для fallback rollout |
| _mutate | Atomic intent/spec handoff по UID/RV, fsync, неизвестный исход/read-back и bounded CAS reread |
| _bind | Проверяет UID и допустимый канонический spec hash; annotation generation не выдаётся за template identity |
| _wait | Ждёт обновлённую готовую группу, actual heap/resources и новые identities при изменении template |
| apply | Читает previous actual config, делает dry-run, начинает durable applying, затем сохраняет applied cohort |
| accept | Требует тот же applied cohort/restarts; caller отдельно отвечает за SLO assessment |
| rollback | Возвращает rollback_spec, ждёт фактическую previous config, пишет rolled_back |
| recover | Откатывает pending rollout либо проверяет completed config; более новый resource-intent передаёт правильному актуатору |

Если нормализованный template совпадает с прежним и actual config уже соответствует кандидату, не требуется искусственный restart. Result сообщает requires_new_pods=false. Для настоящего изменения template old Pod UID и JVM run ID не могут быть выданы за новые.

## JVM options без shell

OpenJDK Java 21 parse_options_buffer разбивает строку по whitespace, поддерживает quoted sections и сообщает ошибку для незакрытой quote. Backslash не превращает её в команду shell. Наш parser сохраняет исходные non-heap tokens, включая quotes и пути, и заменяет только heap tokens. Их позиция сохраняется, чтобы одинаковая конфигурация не меняла template без необходимости.

Нелитеральный JAVA_TOOL_OPTIONS, дубликаты переменной, _JAVA_OPTIONS/JDK_JAVA_OPTIONS или heap flags в command/args требуют явной интеграции. Код не стирает неизвестные настройки в попытке получить желаемые heap bytes. Финальное подтверждение — реальный MemoryMXBean нового процесса.

> [!exam]
> Почему не достаточно успешного PATCH? Он подтверждает desired spec. Новые Pod могут ещё отсутствовать, быть NotReady, не пройти quota или запускать JVM с другими фактическими параметрами. Нужны API readiness, новая идентичность процесса и runtime configuration.

## Реальный normal run

Run 57011094abaf PASS:

1. Принят in-place CPU request/limit 600/1100m вместо 500/1000m.
2. Promotion записал 600/1100m в template и заменил обе JVM. Время операции около 18.41s; сохранено 37 availability samples.
3. Следующий rollout установил Xms192m/Xmx640m при прежних CPU/memory. Оба фактических процесса подтвердили heap; время около 18.40s и 37 samples.
4. Rollback вернул previous accepted config, затем cleanup вернул исходный baseline Xms128m/Xmx512m и CPU500/1000m.

Это функциональные длительности операций локального kind стенда, а не доказательство ускорения приложения. Availability samples описывают Deployment при опросах. Они не заменяют black-box HTTP availability и не доказывают нулевой downtime между опросами.

## Реальный failed rollout

Run 1adafbd62657 PASS: candidate requests.cpu=3 на реплику. ResourceQuota=4 не позволила завершить rollout. В настоящих Events FailedCreate записано: requested CPU3 при used CPU3500m и limit CPU4. Actuator распознал отказ, восстановил предыдущий template/config и подтвердил rolled_back. Последующие успешные проверки не удаляют факт failed trial из журнала.

## Границы текущего checkpoint

83 unit + 60 HTTP integration tests, strict Pyright 0 errors. Включены normalization/noop, promotion, previous actual rollback, pending handoff, недоступный resize API, failed/timed-out rollout, неизвестный write, повреждённый intent и новый журнал recovery. Отдельный negative test проверяет, что при делегировании recovery не теряется заданный native reserve: используется policy вызывающего актуатора.

Run 4502583af72c PASS: дочерний процесс применил heap192/640 и завершился os._exit(23) без cleanup. Новый holder дождался наблюдаемого TTL, прочитал rollout intent с новым локальным журналом и восстановил heap128/512 с прежними ресурсами. Общее recovery с ожиданием Lease и обратным rollout — около 50.64s.

Run e2cd6c2b3e3d PASS: переход Burstable → Guaranteed выполнен через rollout с равными CPU/memory requests и limits. Проверен настоящий status.qosClass обоих Pod; затем rollback вернул исходный Burstable и ресурсы. Guaranteed не означает иммунитет к OOM или гарантированный p99.

Post-rollout collector95e03d873aa6 PASS: 800/800 requests, 9/9 complete points, max source age6.279s, неизменный измерительный cohort. Свои loopback forward processes завершены. Это функциональный collector test, не оценка производительности через прямой Service.

На Windows ранний native JVM banner может использовать Cp1251 даже при UTF-8 console. Поэтому дополнительная Java21 проверка options читает числовые codepoints и heap bytes через JSON: NBSP внутри property сохранился как codepoint160, initialHeap134217728 и maximumHeap671088640. ASCII whitespace в option parser не смешивается с Unicode str.isspace; проверка JVM-native semantics не подменяется shell parsing.

> [!exam]
> Зачем сохранять расходы rollout в дипломе? Алгоритм может находить выгодную конфигурацию, но слишком часто перезапускать JVM. Нужно сравнивать качество стационарной работы, стоимость поиска, прогрев и нарушения сервиса во время переходов. Успешный поиск на графике acquisition этого не доказывает.

Источники: [Kubernetes Deployment](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/), [OpenJDK Java 21 option parser](https://github.com/openjdk/jdk21u/blob/master/src/hotspot/share/runtime/arguments.cpp), ADR0004 в docs/adr.
