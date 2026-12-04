# Памятка: новый пункт регламента за 15 минут

Порядок проверен двумя репетициями 2026-12-03 (подробности — `docs/tasks/RULE_PLAYBOOK/`,
`docs/tasks/NET_REFERENCE/`):
- числовой порог: «газовые баллоны не ближе 5 м» — 13 файлов, +161 строка;
- «решает человек»: «замкнутое пространство — только после анализа воздуха, не указан — решает
  человек» — меньше минуты работы, ни один старый тест не пришлось править.
Краткий чеклист — AGENTS.md §6; здесь — что именно писать и где споткнуться.

## 0. До кода: трактовка (2 мин)

Ответить и записать в `docs/ROADMAP.md` §2 (таблица трактовок):

1. **Порог**: «ближе N» = `< N`, «не ближе N» = `≥ N` — ок, «более N» = `> N`. Ровно на пороге — что?
2. **Не упомянуто** в заявке → пункт *не применяется* (как склад в П3), *неясно* (как огнетушитель
   в П4 → ЭСКАЛИРОВАТЬ) или *нарушение* (как номер наряда в П1)?
3. **Приблизительно** («около 5 м») — общий допуск ±15 % из YAML; интервал через порог → неясно.
4. Требует ли пункт **решения человека** (как П6) — тогда статус `NEEDS_HUMAN`.

## 1. Регламент — `config/regulation.yaml` (1 мин)

```yaml
  - id: П8
    title: Газовые баллоны
    text: >-
      Газовые баллоны (кислород, пропан, ацетилен) должны находиться
      не ближе 5 м от места огневых работ.
    params:
      min_distance_m: 5
```

После этого загрузка падает: «для пункта П8 нет функции проверки в logic/rules.py» — так и задумано, переходим к коду.
Порог — только в `params`, в коде — `ctx.param("min_distance_m")`.

## 2. Факты — `src/fire_permit/models.py`, класс `Facts` (2 мин)

```python
    gas_cylinders: TriFact = Field(
        default_factory=TriFact,
        description="Упомянуты ли газовые баллоны на месте работ (П8).",
    )
    gas_cylinders_distance_m: NumberFact = Field(
        default_factory=NumberFact,
        description="Расстояние от баллонов до места огневых работ, метры (П8).",
    )
```

**Обязательно `default_factory`.** Без него старые ответы модели и все поддельные ответы в тестах
перестают проходить схему. С ним: модель не прислала поле → «неизвестно» → безопасная сторона.
`description` попадает в JSON-схему, которую видит модель.

Типы: `TriFact` (да/нет/неизвестно), `NumberFact` (интервал `low`–`high`, `approximate`),
`DateFact`, `TextFact`, `ApprovalFact`, `LocationFact`. У каждого — `quote`.

## 3. Проверка — `src/fire_permit/logic/rules.py` (4 мин)

Числовой порог «не ближе N» (по образцу П3):

```python
@register("П8", "min_distance_m")
def check_gas_cylinders(f: Facts, ctx: RuleContext) -> RuleResult:
    limit = ctx.param("min_distance_m")
    limit_s = format_number(limit)
    dist = f.gas_cylinders_distance_m
    if not dist.known:
        if f.gas_cylinders.value == "yes":
            return ctx.result(
                S.UNKNOWN,
                "баллоны на месте работ, расстояние не указано" + _quote(f.gas_cylinders.quote),
                ["расстояние от газовых баллонов до места работ, м"],
            )
        return ctx.result(S.NOT_APPLICABLE, "газовые баллоны на месте работ не упомянуты")
    desc = _describe_number(dist, "м")
    lo, hi = _widened(dist, ctx)  # «около» → ± approx_tolerance
    close = below(lo, hi, limit)  # "yes" / "no" / "unknown"
    if close == "no":
        return ctx.result(S.OK, f"баллоны в {desc} — не ближе {limit_s} м")
    if close == "yes":
        return ctx.result(S.VIOLATED, f"баллоны в {desc} — ближе {limit_s} м" + _quote(dist.quote))
    return ctx.result(
        S.UNKNOWN,
        f"баллоны в {desc} — нельзя установить, ближе ли {limit_s} м",
        ["точное расстояние от газовых баллонов до места работ, м"],
    )
```

«Решает человек» (по образцу П6; второй репетиции хватило этого шаблона и двух полей `TriFact`):

```python
@register("П8")
def check_confined_space(f: Facts, ctx: RuleContext) -> RuleResult:
    if f.confined_space.value != "yes":
        return ctx.result(S.NOT_APPLICABLE, "работы в замкнутом пространстве не упомянуты")
    where = "работы в замкнутом пространстве" + _quote(f.confined_space.quote)
    if f.air_analysis.value == "yes":
        return ctx.result(S.OK, f"{where}, анализ воздушной среды сделан")
    if f.air_analysis.value == "no":  # прямо сказано «не делали» — нарушение, а не человек
        return ctx.result(
            S.VIOLATED, f"{where}, анализа воздушной среды нет", ["анализ воздушной среды"]
        )
    return ctx.result(
        S.NEEDS_HUMAN,
        f"{where}, анализ воздушной среды не указан — решение принимает человек",
        ["анализ воздушной среды"],
    )
```

`NEEDS_HUMAN` даёт `ЭСКАЛИРОВАТЬ` с этим пунктом и П7; `missing` уходит в ответ.

Другие формы: «должно быть» — как `check_safety_post` (П4: `no` → `VIOLATED`, `unknown` → `UNKNOWN`);
«более N» — `exceeds(lo, hi, limit)` (П5, П6).
Агрегация подключается сама: `ОТКАЗАТЬ` при любом `VIOLATED`, иначе `ЭСКАЛИРОВАТЬ` при `UNKNOWN`
или `NEEDS_HUMAN` (+ П7), иначе `ДОПУСТИТЬ`. Объяснение и `missing` — из `RuleResult`.

## 4. Перепроверка — `src/fire_permit/logic/evidence.py` (1 мин, для чисел)

Без этого шага поле всё равно безопасно: значение без настоящей цитаты из заявки сбрасывается
в «неизвестно» (общая проверка для полей без своей перепроверки). Для числа лучше подключить
парсер — тогда значение берётся из цитаты, а не со слов модели:

```python
            "gas_cylinders_distance_m": _check_number(
                "расстояние до баллонов", facts.gas_cylinders_distance_m, text, parse_lengths_m, notes
            ),
```

Для признака «да», ведущего к допуску, — строка в `tri` с `needs_quote_for={"yes"}`
(общая проверка и так требует цитату). Чтобы «да» с отрицанием в цитате («анализ не делали»)
не проходило — одна строка в цикле отрицаний `_cross_check`:

```python
(("air_analysis", "анализ воздушной среды"),)
```

**Пункт «не упомянуто — не применяется»** (как П3, П6 и оба пробных П8) опасен в одну сторону:
модель пропустила «в колодце» → пункт не применяется → допуск. Если есть время — ключевые слова
в страховку (`_cross_check`, по образцу склада и высоты): явное слово в тексте при ответе модели
«нет» → признак «да». Тест `test_safety_net_agrees_with_reference_facts` сразу покажет, если новые
слова спорят с эталоном кейсов eval или заявок 1–11 (лишняя эскалация).

## 5. Промпт — новая версия (2 мин)

```bash
# от действующей версии (DEFAULT_PROMPT в src/fire_permit/prompts.py) — к следующей номеру;
# на 2026-12-04 действующая — extract_v2, значит новая — extract_v3. Старые версии не правятся.
cp prompts/extract_v2.md prompts/extract_v3.md
```

В `extract_v2.md` — строка о новых полях в «Как заполнять» и поля в примере ответа (тест
`test_prompt_example_is_valid_facts` проверяет пример схемой). В `src/fire_permit/prompts.py`:
`DEFAULT_PROMPT = "extract_v3"`. Журнал пишет версию и sha256 итогового промпта.
Ветки репетиций `scratch/*` отходят от старого `main` и сами создают `extract_v2.md` — как образец
кода годятся, сливать их нельзя.

## 6. Тесты и eval (3 мин)

- `tests/test_rule_<кратко>.py` — границы: ровно порог, чуть ближе, «около» на пороге, «до N»,
  не упомянуто, упомянуто без числа.
- `data/eval/cases.yaml` — 3 кейса: выполнено, нарушено, неясно (поле `why` обязательно).
- `tests/test_eval_reference.py` — эталонные факты для каждого нового граничного кейса
  (`test_every_edge_case_has_reference_facts` напомнит).

Списки пунктов и версия промпта в тестах берутся из регламента и `DEFAULT_PROMPT`:
чужие тесты новый пункт не ломает.

## 7. Проверка и слияние (1–2 мин)

```bash
.venv/Scripts/python -m pytest -q && .venv/Scripts/python -m ruff check . && .venv/Scripts/python -m ruff format --check .
.venv/Scripts/python -m fire_permit eval --only E28,E29,E30     # с ключом: живая модель на новых кейсах
```

Затем ROADMAP §2 (трактовка), README (число фактов, список пунктов), `results.json` и
`eval_report.md` — если менялись ответы; слияние по AGENTS.md §4 шаг 6.

## Подводные камни

| Что | Признак | Что делать |
|---|---|---|
| поле без `default_factory` | десятки упавших тестов «Field required» | добавить `default_factory` |
| пункт в YAML без проверки | загрузка: «для пункта П8 нет функции проверки» | `@register("П8", …)` |
| параметр в YAML не совпадает с `@register` | загрузка: «не заданы параметры» / «неизвестные параметры» | имена в YAML и декораторе одинаковые |
| старый промпт правится на месте | нарушение AGENTS.md §2.10, журнал врёт | новая версия файла |
| `{{SCHEMA}}` строится из `Facts` | новые поля видны и в `extract_v1` | всегда новая версия промпта; sha256 в журнале различает |
| кейс eval без эталонных фактов | падает `test_every_edge_case_has_reference_facts` | строка в `FACTS` |
| отрицательные числа (температура) | «−32», «-32», «минус 32» читаются как 32 (`_parse_all` знака не видит) | свой парсер со знаком и тест на каждую форму — до функции проверки |
| слово страховки в тексте кейса не про то («наблюдающий снаружи», «на улице ветер») | падает `test_safety_net_agrees_with_reference_facts` | сузить слово или отрицание в окне |
