# Агент допуска к огневым работам

Читает заявку на огневые работы свободным текстом и выносит решение по регламенту П1–П7:
`ДОПУСТИТЬ`, `ОТКАЗАТЬ` или `ЭСКАЛИРОВАТЬ` — с номерами пунктов, объяснением и списком
недостающих данных.

> Статус: каркас проекта (задание `BOOTSTRAP`). Архитектура и план — [docs/ROADMAP.md](docs/ROADMAP.md).
> Разделы о качестве, стоимости и ограничениях появятся по мере выполнения заданий.

## Быстрый старт (локально)

Нужен Python 3.12.

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt -e .     # Windows: .venv\Scripts\python
cp .env.example .env                                             # заполнить LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
.venv/bin/python -m pytest -q
```

## Docker

```bash
docker build -t fire-permit .
docker run --rm -v "$PWD/data":/data --env-file .env fire-permit      # /data/input.json → /data/output.json, журнал в /data/journal/
docker run --rm --entrypoint ./run_tests.sh fire-permit              # тесты внутри контейнера
```

Переменные окружения: `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` (любой OpenAI-совместимый API).
