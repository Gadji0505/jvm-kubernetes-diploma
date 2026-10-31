# Ограниченный факторный опыт: CPU limit и длительность прогрева

Версия 1, 2026-10-31. **План до новых данных; executor/seal ещё требуются.** Это отдельный exploratory follow-up после завершённой серии 40/80/160s. Старые outcomes, порог 5% и отказ выбора прогрева не изменяются. Старые runs не объединяются с новыми повторениями.

## Вопрос и предел вмешательства

Исходные CPU/160 окна показывали изменчивый p95 и throttled periods при относительно небольшом scheduler lag. Дополнительные исторические counters компиляции росли на обеих нагрузках. Эти наблюдения не устанавливают причину.

Проверяются два заранее выбранных фактора: warmup 160/640 с и CPU limit 1000/2000m **на каждый из двух target контейнеров**. CPU request остаётся 500m. Явный ActiveProcessorCount не добавляется. По [Java 21 java command](https://docs.oracle.com/en/java/javase/21/docs/specs/man/java.html) этот флаг меняет число CPU для расчёта некоторых thread pools. Поэтому CPU-limit intervention здесь включает возможную JVM ergonomics; опыт не называется изолированным тестом CFS. Число availableProcessors и фактические параметры запуска сохраняются до/после каждого окна.

Текущий read-only snapshot подтвердил availableProcessors=1 и cpu.max=100000/100000 при limit1000m на обоих контейнерах, без явного ActiveProcessorCount. Это снимок существующей cohort после рестарта среды, не fresh trial и не доказательство эффекта 2000m. Namespace quota: limits.cpu8, requests.cpu4, limits.memory8Gi, requests.memory4Gi, pods8; запланированные target+runner должны проверяться по фактическому использованию quota перед запуском.

## Дизайн и бюджет

Пять последовательных временных блоков, в каждом все четыре комбинации факторов в случайном порядке: **20 deployment-level runs**, по пять на treatment. Seed порядка79032; authoritative serialized schedule сохраняется до Job. Traffic/search seed3000+block одинаков для четырёх treatments блока. Ни HTTP requests, ни Pod, ни половины окна не являются независимыми повторениями.

CPU workload: 2000000 iterations, allocation0/retain0/block64KiB, deterministic400RPS, concurrency32, timeout5s. Static B1, measurement120s, cooldown5s. Один target контейнер на Pod; heap128/512MiB, G1, memory requests/limits512/1024MiB, CPU request500m неизменны. Единственное ресурсное различие treatments — CPU limit1000/2000m. Для валидации конфигурации domain CPU-limit axis расширяется с1500 до2000m; остальные оси, safety/SLO и native reserve128MiB не ослабляются.

Всего planned arrivals4160000: warmup3200000 и measure960000. Измерительных окон2400s, warmup8000s, суммарно10400s (2h53m20s) без maintenance/export/cooldown. Это план, не successes или фактическая wall duration. Ни дополнительных arms, ни автоматического удвоения прогрева после результата не будет. 640s — заранее выбранный четырёхкратный контраст, а не доказанная длительность steady state или рекомендация источника.

## Инициализация и исполнение

Перед каждым run новая пара JVM через production Lease/RolloutActuator: Xms192→128 с выбранным CPU limit на обоих шагах. Before-state может иметь CPU limit предыдущего treatment и должен проверяться по фактической принятой конфигурации; final-state должен точно соответствовать текущему treatment. Проверяются fresh Pod/container/JVM identities, heap/resources, G1, kernel quota/period, restart/OOM0. Lag от final accepted snapshot до warmup start0..60s. Никаких workload probes после fresh initialization; readiness/metrics requests сохраняются как неизбежная часть среды.

Исходный warmup executor/WAL привязан к30runs и CPU limit1000m. Его нельзя запустить с новым schedule или обойти guards. До исполнения требуется отдельный параметризованный executor с теми же intent/attempt/UID receipt/terminal/export/audit инвариантами, полным source/runtime seal и отрицательными тестами. Подготовленные manifests сами по себе не разрешают пропустить этот gate.

Только один writer, VPA Off, все предыдущие controllers terminal; pinned runner07b03/source819e и target0d60 проверяются вновь. Во время warmup/measurement запрещены host builds/tests и посторонний трафик. Job создаётся один раз, backoff0; resume наблюдает тот же UID. Timeout наблюдения не повод создать новый Job. Сбой journal/hash/API/Lease, OOM/restart или invalid data останавливает кампанию для явной диагностики; история сохраняется.

## Измерения, данные и хранение

Первичный отклик — p95 каждого полного120s окна, рядом completion/error/drop/goodput и SLO outcome. SLO/quality те же: p95<=200ms,error<=1%,completion>=99%,coverage>=95%,started>=100,min duration30s,max staleness30s,OOM/restarts0. Valid SLO rejection сохраняется как наблюдение и не заменяется успешным повтором; следующий treatment допускается только после аудита и новой безопасной cohort. Missing/invalid не превращается в ноль или искусственный J.

В каждом run сохранить исходные request logs и Prometheus answers, resource/JVM/kernel snapshots, initialization/operator journals и Job UID/terminal/logs. В отличие от предыдущего post-hoc retrieval, compilation time, GC count/sum, process start и source ages должны быть извлечены и проверены **до slot_audited**; не полагаться на будущую доступность retention1d. Counter increments считаются только между доступными свежими scrapes с явными границами, reset/identity проверяются. Missing initial GC series сохраняется; точное время каждой pause из scrape data не восстанавливается.

Request-only projection4160000×300≈1.248GB raw, не измеренный размер. PVC request1GiB не является доказанной physical quota; нужны actual host/PV свободное место, учёт source/host/Git/archive copies, минимум6GiB host headroom и оценка оставшегося suffix с запасом. До первого Job проверить compression/rehydration по всем source SHA без удаления единственной копии. После каждого run export/archive/rehydration audit выполняется между измерениями.

## Заранее заданный анализ и конечное решение

Все пять run values каждого treatment, mean/sampleSD(ddof1)/CV и SLO outcomes публикуются без accepted-only отбора. Четыре парных контраста по блокам:640/160 при каждом CPU limit и2000/1000 при каждом warmup. Отклик сравнивается на log scale; при пяти полных пригодных парах допустим exploratory95% t-интервал(df4) с независимостью блоков и приблизительной нормальностью log differences как явными предположениями. Неполные пары — raw pairs/описание без выдуманного CI. Интервалы nominal и не дают family-wise95% при нескольких контрастах; p-values/эквивалентность не заявляются.

Половины измерения теперь по60s; diagnostic $|p95_{first}/p95_{last}-1|$ сохраняется с дополнительным вариантом знаменателя. Его нельзя напрямую объединять с прежними30s halves. CPU/throttle, compilation/GC increments и их source spans описываются отдельно. Изменения availableProcessors/thread behavior не скрываются и не приписываются исключительно quota scheduling.

После20planned slots публикуется фактический полный набор или остановленный prefix со всеми причинами. Этот follow-up проверяет различия factors, а не автоматически выбирает прогрев для всех workloads/конфигураций. При непройденных предпосылках основного исследования они остаются нерешёнными; следующая методическая коррекция требует отдельного обоснования и протокола до данных. Main comparisons/ablations/drift/validation и требования всего диплома остаются обязательными. Новая бесконечная лестница не подменяет эти задачи.
