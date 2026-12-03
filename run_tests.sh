#!/usr/bin/env bash
# Запуск тестов. Код выхода 0 — все тесты прошли.
#
#   внутри контейнера:   docker run --rm --entrypoint ./run_tests.sh fire-permit
#   на машине с Docker:  ./run_tests.sh            — соберёт образ и запустит тесты в контейнере
#   локально, без Docker: RUN_TESTS_LOCAL=1 ./run_tests.sh   (из venv с requirements-dev.txt)
#
# Аргументы передаются pytest (например, ./run_tests.sh -k dates).
set -euo pipefail
cd "$(dirname "$0")"

in_container() {
    [ -f /.dockerenv ] || [ -f /run/.containerenv ]
}

if in_container || [ "${RUN_TESTS_LOCAL:-}" = "1" ] || ! command -v docker >/dev/null 2>&1; then
    exec python -m pytest -q "$@"
fi

image="${RUN_TESTS_IMAGE:-fire-permit-tests}"
docker build -q -t "$image" . >/dev/null
exec docker run --rm --entrypoint ./run_tests.sh "$image" "$@"
