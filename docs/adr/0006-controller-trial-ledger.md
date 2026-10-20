# ADR 0006: durable решение перед remote finalize и learning

Дата: 2026-10-19. Статус: ledger реализован; исполнитель полного контура и live E2E ещё открыты.

Дополнение 2026-10-20: concrete controller реализован и проходит протокольные HTTP проверки; live E2E ещё открыт. Ledger schema2 требует реальные restart counts на applied-stage. Safety revoke отменяет keep_candidate до model resolution при несовпадении cohort на финализации, сохраняя оригинальный measurement и policy decision. Это не переписывание истории: veto является новым отдельным событием. После model resolution такой revoke запрещён.

`TrialLedger` использует отдельный строгий поток от модельного журнала и низкоуровневого actuator journal. BEGIN содержит planned UUID до любого применения. Последовательность begun→applied→measuring→decided→complete фиксирует одну физическую пробу. До measuring числовое измерение недопустимо; до durable decision принятие недопустимо.

Решение определяется SLO и objective относительно incumbent в том же контексте; replay пересчитывает его из measurement. Недостаточное качество данных сохраняется в audit как measurement+failure и не обучает GP. Валидное SLO violation обучает constraints после отката.

После durable decision controller должен подтвердить удалённое принятие либо откат и фактическую конфигурацию. Затем `complete` выполняет model tell/fail, а после его fsync — terminal fsync. При аварии между двумя последними записями существующий результат сравнивается целиком и не добавляется второй раз. Расхождение результатов блокирует восстановление.

Proposal, сохранённый перед аварией до controller BEGIN, получает запись unapplied и failure после проверки отсутствия незавершённой remote operation. Параметры окружения, программы нагрузки, модели и протокола должны быть частью binding. Journal не заменяет Lease, server CAS, проверку образа/Deployment и состояние Kubernetes. Гарантия ограничена cooperative writer и наблюдаемыми remote invariants; распределённой атомарности между Kubernetes и локальными файлами нет.

Дополнение2026-10-21: schema4 сохраняет actual initial MemoryEvents на applied-stage; exact kernel counters участвуют в window/final safety veto/recovery. Schema3 требует явной миграции; подробности ADR0011.
