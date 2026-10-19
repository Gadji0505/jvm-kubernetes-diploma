---
tags: [prometheus, telemetry, api, staleness, code]
aliases: [Prometheus adapter]
status: live-prometheus-verified
created: 2026-10-19
---
# Prometheus API и качество данных

Связи: [[11_Java_сервис_и_метрики]], [[12_Open_loop_и_измерение_задержек]], [[04_Допустимость_и_целевая_функция]], [[08_Online_обучение_и_дрейф]].

> [!theory]
> Пустая выборка и измеренный ноль различаются. Пустая выборка означает отсутствие подходящей series, а ноль — наблюдение существующего ряда. Подмена пустоты нулём награждала бы сломанный мониторинг. Аналогично NaN/Inf и partial-result warnings не являются успешным измерением.

HTTP API /api/v1/query возвращает instant result, /api/v1/query_range — range result. Float values представлены строками, timestamps — числами Unix seconds. Наш адаптер принимает vector/matrix float samples; native histograms нужно предварительно проектировать PromQL в подходящую float-метрику. Неподдерживаемые формы отвергаются явно, а не пропускаются [Prometheus API](https://prometheus.io/docs/prometheus/latest/querying/api/).

## Разбор исходника

> [!code]
> `prometheus.py` содержит immutable Sample/Series/QueryResult. _sample проверяет структуру, типы и конечность; parse_result проверяет envelope, kind, labels и уникальность series. Matrix timestamps должны строго возрастать. Warnings по умолчанию блокируют данные; infos сохраняются для дальнейшей оценки. Пустой result остаётся пустым tuple.

ClientOptions ограничивает байты ответа, число range steps, количество попыток, timeout попытки и суммарный deadline. PrometheusClient открывается через async with и закрывает Session. Query parameters кодируются HTTP-клиентом, не конкатенацией в URL. URL с embedded credentials запрещён, bearer token передаётся отдельным header, redirects отключены. Ошибки не печатают Authorization или server body.

HTTP 429/500/502/503/504 и транспортные ошибки допускают bounded retry. Остальные HTTP ошибки не повторяются. Retry-After учитывается, но общий asyncio.timeout не позволяет ему продлить запрос сверх total deadline. Неправильный JSON, NaN, предупреждения и превышение byte budget не исправляются повторным запросом с выдуманным значением.

## Свежесть

Timestamp результата range query — момент вычисления выражения, не обязательно исходный момент scrape. Prometheus может использовать последнее значение в пределах lookback. Поэтому ровная заполненная матрица сама по себе не доказывает отсутствие пропусков или свежесть исходных данных. Для контроля используется отдельное выражение возраста, например `time() - timestamp(jvm_memory_used_bytes{area="heap"})`, и проверяется наличие всех ожидаемых подов.

Также series должна относиться к правильному trial и pod UID. Имя Deployment недостаточно: после rollout одновременно могут оставаться старые и новые поды. Эта причинная привязка входит в следующий измерительный и Kubernetes слой.

## Реальные проверки

8 parser tests проверяют нули/пустоту, float strings, NaN/Inf, типы, warnings, duplicate series, native histograms и timestamp ordering. 5 дополнительных HTTP tests используют настоящий loopback server для retries, rejection, total deadline и byte limit. Полный Python suite: 76 unit + 10 integration, strict Pyright 0 ошибок.

`scripts/smoke_prometheus.py` отдельно запускает настоящие Java target и Prometheus 3.15.0 в собственной Docker network. Prometheus scrape увидел три heap series; 30 warmup + 60 measured completions совпали с JVM counter (90). Проверены instant/range API и actual sample age; scope — local Docker, не Kubernetes. Результат docs/evidence/phase-4-prometheus-live.json ссылается на raw request log. Контейнеры и сеть удаляются только после проверки уникальной ownership label.

Первый live run выявил отсутствие self-scrape: собственная prometheus_build_info не попадает в TSDB автоматически. Конфигурация исправлена отдельным job; повторный live run подтвердил версию. Base image Prometheus закреплён проверенным digest.

> [!exam]
> Почему график продолжает показывать значение после остановки exporter? Query lookback может выбирать старый sample. Нужно смотреть timestamp исходной series, scrape health, freshness и присутствие ожидаемых labels, а не только непрерывную линию.
