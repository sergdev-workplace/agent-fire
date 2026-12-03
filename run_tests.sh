#!/usr/bin/env bash
# Запуск тестов. Контракт: внутри контейнера завершается с кодом 0, если всё прошло.
#   docker build -t fire-permit .
#   docker run --rm --entrypoint ./run_tests.sh fire-permit
# Локально (Linux/macOS/Git Bash) — из активированного venv: ./run_tests.sh
set -euo pipefail
cd "$(dirname "$0")"
python -m pytest -q "$@"
