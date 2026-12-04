# PROMPT_V2 — план

**Цель:** в коде, промпте по умолчанию и схеме нет слова «проверяющий»; качество не хуже `extract_v1`.

**Критерии готовности:**
- `git grep -i проверяющ -- src prompts/extract_v2.md tests README.md` пуст;
- eval на flash и pro: доля правильных не ниже прежней (39/39), опасных ошибок 0;
- `results.json` пересобран с `extract_v2`, решения по заявкам 1–8 правильные;
- тесты и ruff зелёные.

**Что меняется:** `prompts/extract_v2.md` (новый), `src/fire_permit/prompts.py` (версия по умолчанию),
`src/fire_permit/models.py` (описание поля), `results.json`, `eval_report.md`, README/DETAILS (если меняются цифры),
ROADMAP, INDEX.

**Риски:** другая формулировка может изменить, как модель находит инъекции (E17, E18, заявка 8) — проверяется eval.
