# CI_PUBLISH — исследование

## 0. Что уже есть в базе

- `docs/tasks/SUBMIT_CHECK/` — Docker и CI не проверены: нет Docker локально и нет удалённого репозитория.
- `.github/workflows/ci.yml` — задания `lint-and-test` и `docker-tests` (сборка, тесты в контейнере,
  `./run_tests.sh` с машины, контракт `docker run`).
- README «Известные ограничения» — строка «Docker не запускался… CI запустится после публикации».

## 1. Что сделано и найдено

- По просьбе пользователя создан публичный репозиторий, `main` отправлен. Перед отправкой проверена вся
  история `main`: нет `.env`, `TASK.md`, `tmp/`, журналов; значений ключей и личных данных нет.
  Токен для push брался из окружения через credential helper, в `.git/config` не записан.
- Первый прогон CI (run 47275519669, 2026-12-04): оба задания зелёные; в контейнере 525 passed, 1 skipped;
  `./run_tests.sh` с машины — то же; контракт `docker run` — «ok».
- Предупреждение Actions: `actions/checkout@v4` и `actions/setup-python@v5` работают на Node 20, который
  объявлен устаревшим (https://github.blog/changelog/2025-09-19-deprecation-of-node-20-on-github-actions-runners/,
  обращение 2026-12-04). `checkout@v5` и `setup-python@v6` объявляют `using: node24` (action.yml, проверено
  через API 2026-12-04).

## 2. Вывод

Обновить строку README и риск в ROADMAP по факту прогона; поднять версии actions до v5/v6 (минимальные на Node 24).
