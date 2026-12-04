# VERSIONING — TODO

## 0. Что уже есть в базе

MATURITY_REVIEW §3 п. 6: `0.1.0` в двух местах (`pyproject.toml`, `__init__.py`), тегов и CHANGELOG нет;
журнал пишет `app_version` — при любом коде одно и то же.

Решение: версия в `__init__.py`, pyproject берёт её через `[tool.setuptools.dynamic]` (`attr`) — editable-установка
не «залипает» на старой версии в журнале. Альтернатива `importlib.metadata` в коде отвергнута: после правки
pyproject без переустановки журнал врал бы. SemVer с определением «контракта» (вход/выход/коды/журнал).

- [x] 1. `__version__ = "1.0.0"`; `dynamic = ["version"]` в pyproject — сделано 2026-12-04 11:20
- [x] 2. `CHANGELOG.md` (Keep a Changelog, SemVer, что считается контрактом); в образ — для теста — сделано 2026-12-04 11:25
- [x] 3. Версия в выводе `check` — сделано 2026-12-04 11:25
- [x] 4. Тесты `tests/test_version.py`: semver, pyproject, метаданные установки, CHANGELOG, `--version` — сделано 2026-12-04 11:28
- [x] 5. AGENTS §4 шаг 5 (CHANGELOG при изменениях), ROADMAP, INDEX — сделано 2026-12-04 11:30
- [x] 6. Тег `v1.0.0` — создаётся на итоговом коммите после EVAL_CI и OPS_DOCS (локально); push тега — по указанию пользователя — сделано 2026-12-04 12:05
