# ADR 0003 Сохранение намерения при Pod resize

Статус: InPlaceActuator, rollback, recovery и reconciliation реализованы и проверены на настоящем кластере; promotion в Deployment template и отдельный rollout engine остаются следующей задачей.

## Проблема

In-place Pod resize изменяет ресурсы конкретного Pod. Изменение resources в шаблоне Deployment запускает rollout. Следовательно, нельзя одновременно утверждать «обновили шаблон Deployment» и «весь переход произошёл без перезапуска», не предъявив дополнительного механизма.

## Решение

Разделить временную проверку кандидата и сохранение принятой конфигурации. Для кандидата с неизменными JVM flags допустим Pod-only resize после проверки capability API, QoS, native memory reserve, владельцев и фактически применённых status.containerStatuses.resources. До мутации single-writer controller сохраняет durable intent с Deployment UID, предыдущими ресурсами, новыми ресурсами, trial и состоянием операции. Операции используют optimistic concurrency; неоднозначный ответ PATCH требует read-back, а не слепого повтора.

Durable intent хранится в журнале контроллера и в metadata annotation целевого Deployment. Изменение metadata annotation не равно изменению spec.template и само не требует rollout. При создании нового Pod из прежнего шаблона controller обнаруживает расхождение и выполняет reconciliation вне измерительного окна. Любая замена Pod/контейнера/JVM внутри окна аннулирует наблюдение. Под без работающего контроллера может вернуться к базовым ресурсам шаблона; система не выдаёт это за сохранённую оптимальную конфигурацию.

Для постоянного закрепления принятой конфигурации обновить Deployment template и измерить вызванный этим rollout отдельно. Изменение Xms/Xmx всегда требует нового процесса JVM в данной реализации и проходит через rollout. После него требуется новый прогрев и новая проверка; метрики старого процесса не присваиваются новому.

Уточнение по Kubernetes 1.36.4: изменение Deployment annotations увеличивает metadata.generation, поскольку annotations копируются в ReplicaSet. Поэтому intent нельзя привязать к неизменному generation. Начальное generation сохраняется для аудита; перед каждым изменением проверяются Deployment UID и SHA-256 канонического spec. Аннотации intent не входят в spec. В measurement window generation по-прежнему должен оставаться неизменным. Источник: Kubernetes pkg/registry/apps/deployment/strategy.go v1.36.4, PrepareForUpdate.

При восстановлении pending trial контроллер сначала возвращает ранее принятую безопасную конфигурацию и подтверждает фактическое состояние. Он не продолжает незавершённый trial как успешный. Активный VPA с update mode, меняющим те же ресурсы, запрещает запуск своего актуатора.

## Проверки реализации

- Отсутствие resize API приводит к явно зарегистрированному rollout fallback.
- Перед PATCH проверены Lease, UID/resourceVersion и отсутствие активного VPA.
- После resize проверены применённые request/limit, conditions и неизменность JVM identity.
- Crash между intent и частичным resize приводит к восстановлению/rollback по intent.
- Новый Pod из старого шаблона не допускается в измерение до reconciliation.
- Promotion в template учитывает перезапуск и период недоступности.

Evidence: phase-5-cohort-live-589e10e7cde8.json подтверждает два Pod CPU/memory apply, accepted-intent reconciliation заменённого Pod, rollback и восстановление новым процессом/журналом после os._exit(23). Phase-5-cohort-live-9a2bdd7996d4.json подтверждает реальный partial apply, ResourceQuota 403 для второго Pod и полный rollback. HTTP fault tests дополняют live scope случаями NotReady/Infeasible, изменённого spec, чужого VPA/Lease и неизвестного write outcome. Promotion и rollout остаются неподтверждёнными; эти evidence не закрывают всю фазу 5 или online controller.
