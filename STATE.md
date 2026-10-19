# Состояние разработки

Дата: 2026-10-19, Europe/Moscow.

## Current Phase & Step
Фаза 2.1–2.3 реализованы и протестированы: GP, acquisition и hybrid acquisition search. Подготовка промежуточного checkpoint; затем 2.4 online ask/tell с журналом и обнаружением дрейфа.

## Completed
Фаза 0: каталоги, сохранённое задание + SHA-256, ROADMAP, README, требования R01–R18, ADR, шесть заметок и валидатор навигации. Коммит `d3d78f4`.
Фаза 1: domain.py, objective.py, политики SLO/quality, Pareto front и 20 доменных тестов. Коммит `5548ba2`.

## Test Status
Последний полный suite: `python -m unittest discover -s 'tests/unit' -v` (bundled Python, OPENBLAS_NUM_THREADS=1): `Ran 43 tests in 0.187s ... OK`. Лог: docs/evidence/phase-2-search-tests.txt. Аналитически проверены GP posterior, ядра, noisy duplicates, affine scaling, EI и constrained feasibility. Четыре acquisition search метода проверены на точный бюджет, воспроизводимость и допустимость ресурсов.
Проверены реальные команды: `java -version` — Temurin 21.0.11; `kubectl version --client` — v1.36.1.
`docker version` — FAIL: Docker Desktop Linux Engine pipe отсутствует. Контейнерные проверки не проводились.
`git status --short --branch` — Git существует, master, коммитов нет; два исходных извлечённых текста не отслеживаются.

## Obsidian Sync
Девять заметок; добавлена `07_GP_и_гибридный_поиск.md` с выводом Cholesky/evidence, аналитическими эталонами и разбором функций GP/acquisition/search. MOC синхронизирован.

## Next Immediate Action
Повторно проверить suite после обновления wiki-ссылок, сохранить промежуточный checkpoint. Затем реализовать online.py, проверить воспроизводимость, сохранение/восстановление pending trial, отсутствие повторного использования одного удачного замера, дрейф и изменение контекста. Фаза 2 ещё не завершена; direct-search baselines и online integration впереди.

## Объём обязательств
Полное задание: `C:/Users/User/.codex/attachments/92f4ebbd-b94e-4873-8a5c-e915ba693418/pasted-text-1.txt`.
Система должна включать Java 21 target-service, online Bayesian optimizer с гибридными метаэвристиками, генератор нагрузки, реальную интеграцию Prometheus/Kubernetes, requests/limits/QoS/RBAC/VPA/in-place resize, тесты, академические главы и подробную связанную базу Obsidian. Фаза 0 не является завершением цели.
