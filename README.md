# Агент допуска к огневым работам

Читает заявку на огневые работы свободным текстом и выносит решение по регламенту П1–П7:
`ДОПУСТИТЬ`, `ОТКАЗАТЬ` или `ЭСКАЛИРОВАТЬ` — с номерами пунктов, объяснением и списком
недостающих данных.

> Статус: агент и CLI готовы; eval и итоговый README — следующие задания.
> Архитектура и план — [docs/ROADMAP.md](docs/ROADMAP.md).

## Быстрый старт (локально)

Нужен Python 3.12.

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt -e .     # Windows: .venv\Scripts\python
cp .env.example .env                                             # заполнить LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
.venv/bin/python -m pytest -q
.venv/bin/python -m fire_permit run                              # data/input.json → data/output.json, журнал в data/journal/
.venv/bin/python -m fire_permit journal show 8                   # разбор решения по заявке 8 из журнала
```

`run` принимает `--input`, `--output`, `--journal`, `--workers N` (параллельно, по умолчанию 4),
`--prompt` (версия промпта), `--env-file` (по умолчанию `.env`; переменные окружения главнее).
Прогресс и итог (решения, токены, время) печатаются в stderr.

Коды выхода `run`: `0` — все заявки обработаны (эскалация из-за сбоя модели — тоже результат);
`2` — вход не JSON-список или не загружен регламент/промпт (`output.json` не пишется);
`3` — журнал не записан: такие решения заменены на `ЭСКАЛИРОВАТЬ`; `4` — не записан `output.json`.
Плохая отдельная запись (нет `text`, не строка, пустая, слишком длинная) не останавливает пакет —
по ней `ЭСКАЛИРОВАТЬ`. `id` в ответе — того же типа, что во входе.

## Docker

```bash
docker build -t fire-permit .
docker run --rm -v "$PWD/data":/data --env-file .env fire-permit      # /data/input.json → /data/output.json, журнал в /data/journal/
docker run --rm --entrypoint ./run_tests.sh fire-permit              # тесты внутри контейнера
```

Переменные окружения: `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` (любой OpenAI-совместимый API).
