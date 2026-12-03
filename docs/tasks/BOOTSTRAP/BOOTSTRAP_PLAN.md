# BOOTSTRAP — план реализации

## Цель

Репозиторий, в котором следующий агент сразу начинает задание `RULES_ENGINE` по AGENTS.md.

## Критерии готовности

- [x] `AGENTS.md`, `CLAUDE.md`, `docs/ROADMAP.md`, `docs/INDEX.md`, шаблоны задач.
- [x] `.venv` создаётся по инструкции, `pytest` и `ruff` зелёные.
- [x] `Dockerfile`, `run_tests.sh`, CI-workflow на месте.
- [x] `TASK.md`, `.env`, `.venv`, `tmp/` не попадают в git.
- [ ] `docker build` и `run_tests.sh` в контейнере — проверяются CI (локально Docker нет).

## Что меняется

Всё создаётся с нуля: `pyproject.toml`, `requirements*.txt`, `src/fire_permit/`, `tests/`,
`config/`, `prompts/`, `data/eval/`, `docs/`, `.github/workflows/ci.yml`, служебные файлы.

## Как проверяем

`pytest -q`, `ruff check .`, `ruff format --check .`, `git status --ignored` (TASK.md и
временное игнорируются).

## Риски и вне задания

Команды `run`/`eval` CLI, регламент, промпт — следующие задания (ROADMAP §3).
`CMD` в Dockerfile ссылается на команду `run`, которая появится в `CLI_DOCKER`.
