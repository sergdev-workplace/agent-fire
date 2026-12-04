# База документации

Перед исследованием, поиском в интернете или вопросом пользователю — искать здесь
(AGENTS.md §4, шаг 1). Каждый новый документ добавляется строкой с ключевыми словами.

| Документ | О чём | Ключевые слова |
|---|---|---|
| [README.md](../README.md) | Запуск, устройство агента, качество, ограничения | запуск, docker, env, eval, стоимость |
| [AGENTS.md](../AGENTS.md) | Правила работы агентов-разработчиков в репозитории | правила, ветки, worktree, TODO, коммиты, новое правило регламента |
| [docs/ROADMAP.md](ROADMAP.md) | Контракт сдачи, архитектура, трактовки регламента, план заданий | контракт, архитектура, П1–П7, границы, 6 месяцев, 10 м, 10 м/с, 1,8 м, инъекции, задания |
| [docs/tasks/_templates/](tasks/_templates/) | Шаблоны RESEARCH / PLAN / TODO | шаблон, задание |
| [docs/tasks/BOOTSTRAP/](tasks/BOOTSTRAP/) | Начальная настройка репозитория и окружения | venv, uv, pyproject, lock, Dockerfile, CI, run_tests.sh |
| [docs/tasks/RULES_ENGINE/](tasks/RULES_ENGINE/) | Движок правил: факты-интервалы, проверки П1–П7, реестр, YAML-регламент, агрегация | Facts, интервал, около, approx_tolerance, relativedelta, реестр проверок, enabled, missing, rules, разбор дат, сезоны, м/с, км/ч |
| [docs/tasks/LLM_EXTRACTION/](tasks/LLM_EXTRACTION/) | Извлечение фактов моделью: промпт, клиент, разбор ответа, проверка цитат, сбои, decide() | промпт, extract_v1, response_format, json_object, temperature, max_completion_tokens, таймаут, повтор, цитата, галлюцинация, инъекция, guard, FakeLLM, pytest -m llm |
| [docs/tasks/JOURNAL/](tasks/JOURNAL/) | Журнал решений: JSONL на запуск, снимок meta.json, поиск по id заявки, сводка для разбора | журнал, journal, JSONL, run_id, meta.json, fsync, sha256, разбор спорного случая, find_records, format_record, секреты |
| [docs/tasks/CLI_DOCKER/](tasks/CLI_DOCKER/) | Командная строка и Docker: пакетный прогон по контракту, коды выхода, journal show | CLI, run, input.json, output.json, results.json, docker run, env-file, .env, кавычки, workers, потоки, коды выхода, JournalError, journal show, CI |
| [docs/tasks/EVAL/](tasks/EVAL/) | Eval: набор кейсов, оценка и классы ошибок, отчёт, сравнение моделей | eval, cases.yaml, кейсы, граничные случаи, why, опасная ошибка, лишняя эскалация, матрица, p50, p95, токены, стоимость, prices.yaml, сравнение моделей, --models, --only, --strict, eval_report.md |
| [docs/RULE_PLAYBOOK.md](RULE_PLAYBOOK.md) | Памятка: новый пункт регламента за 15 минут — шаги, шаблоны кода, подводные камни | новый пункт, правило на защите, П8, regulation.yaml, register, default_factory, extract_v2, DEFAULT_PROMPT, эталонные факты, репетиция |
| [docs/tasks/RULE_PLAYBOOK/](tasks/RULE_PLAYBOOK/) | Репетиция добавления пункта, устранение лишних правок, общая проверка неподключённых полей | репетиция, scratch/rule-rehearsal, ADMIT_RULES, ALL_RULES, _check_unwired, неподключённое поле |
| [docs/tasks/HARDENING/](tasks/HARDENING/) | Страховка кодом от ошибок модели в опасную сторону; пути к ресурсам в Docker; проверка на чистой копии | страховка, перекрёстная проверка, cross_check, ключевые слова, склад ГСМ, высота, работаю один, открытая площадка, устно, отрицание, настоящая цитата неверное значение, REGULATION_PATH, PROMPTS_DIR, EVAL_CASES_PATH, чистая копия, рабочая папка |
| [docs/tasks/HARDENING_FP/](tasks/HARDENING_FP/) | Страховка без лишних эскалаций: отрицание и отсутствие рядом с признаком | ложные срабатывания, отрицание, вывезен, бывший, под крышей, окно слов, _affirmed, E28 |
| [docs/tasks/NET_REFERENCE/](tasks/NET_REFERENCE/) | Вторая репетиция (пункт «решает человек»); страховка проверяется на эталонных фактах | репетиция, решает человек, NEEDS_HUMAN, замкнутое пространство, scratch/rule-rehearsal-human, test_safety_net_agrees_with_reference_facts, E09, на улице, снаружи |
| [docs/tasks/EVAL_RUN/](tasks/EVAL_RUN/) | Живой прогон eval на DeepSeek, results.json, цены, цифры в README | eval_report.md, results.json, DeepSeek, deepseek-v4-flash, deepseek-v4-pro, 9router, prices.yaml, цены, рассуждения, таймаут, стабильность, повторные прогоны |
| [docs/tasks/EVAL_FIXES/](tasks/EVAL_FIXES/) | Исправления по первому живому eval: противоречивые даты инструктажа, лимит токенов ответа | E21, две даты, промежуток, distinct_full_dates, _briefing_dates, LLM_MAX_OUTPUT_TOKENS, 4000, finish_reason length, рассуждения, DeepSeek V4 Pro |
| [docs/tasks/WIND_MAX/](tasks/WIND_MAX/) | Несколько скоростей ветра в цитате — берётся наибольшая | ветер, прогноз, порывы, E12, _strongest, several, _check_number, П5 |
| [docs/DETAILS.md](DETAILS.md) | Подробности к README: коды выхода, набор eval, живые прогоны и находки, поля журнала, ограничения подробнее | README, подробности, коды выхода, eval, E21, E12, журнал, ограничения, run_tests.sh |
| [docs/tasks/SUBMIT_CHECK/](tasks/SUBMIT_CHECK/) | Сверка с заданием по пунктам перед сдачей | контракт, Dockerfile, data/input.json, test_docker_layout, README 1–2 страницы, таймаут 90, run_tests.sh, Docker не проверен |
| [docs/tasks/CI_PUBLISH/](tasks/CI_PUBLISH/) | Публикация на GitHub и первый прогон CI: Docker и контракт проверены | GitHub, CI, Actions, push, публичный репозиторий, docker build, Node 24 |
| [docs/tasks/PROMPT_V2/](tasks/PROMPT_V2/) | Промпт extract_v2: формулировка про инъекции без слова «проверяющий», перепрогон eval | промпт, extract_v2, injection_suspected, DEFAULT_PROMPT, честность |
| [docs/tasks/MULTI_ENDPOINT/](tasks/MULTI_ENDPOINT/) | Несколько OpenAI-совместимых endpoints; выборочная проверка на gpt-5.5; гонка в фолбэках клиента | endpoints.yaml, модель@endpoint, OPENAI_API_KEY, gpt-5.5, --models, гонка, потокобезопасность, max_completion_tokens |
| [docs/tasks/PLAYBOOK_FIX/](tasks/PLAYBOOK_FIX/) | Памятка нового пункта: следующая версия промпта extract_v3; минус в числах | RULE_PLAYBOOK, extract_v3, scratch, отрицательные числа, температура |
| [docs/tasks/MATURITY_REVIEW/](tasks/MATURITY_REVIEW/) | Зрелость для передачи другой команде: измерения (mypy, покрытие, сложность, аудит), пробелы эксплуатации, план | эксплуатация, runbook, мониторинг, journal stats, doctor, mypy, Dependabot, версия, CHANGELOG, ПДн |
| [docs/tasks/JOURNAL_STATS/](tasks/JOURNAL_STATS/) | Сводка по журналу для эксплуатации: сбои по причинам, порог тревоги | journal stats, мониторинг, доля сбоев, эскалации, p95, стоимость, --max-failure-share |
| [docs/tasks/DOCTOR/](tasks/DOCTOR/) | Команда check: готовность окружения до первого пакета | check, doctor, пробная заявка, переменные, ключ, журнал, --offline |
| [docs/tasks/TYPES_CI/](tasks/TYPES_CI/) | Строгая проверка типов и аудит зависимостей в CI, Dependabot | mypy, strict, pip-audit, Dependabot, CI, типы |
| [CHANGELOG.md](../CHANGELOG.md) | История версий агента и правила SemVer для контракта | версия, CHANGELOG, SemVer, выпуск, app_version |
| [docs/tasks/VERSIONING/](tasks/VERSIONING/) | Единый источник версии и CHANGELOG | __version__, dynamic version, CHANGELOG, 1.0.0 |
| [docs/tasks/EVAL_CI/](tasks/EVAL_CI/) | Eval на живой модели в GitHub Actions как ворота перед сменой модели/промпта | eval.yml, workflow_dispatch, секреты, --fail-on-dangerous, артефакты |
| [docs/OPERATIONS.md](OPERATIONS.md) | Эксплуатация: развёртывание, коды выхода, сигналы и пороги, инциденты, изменения, данные журнала | эксплуатация, runbook, мониторинг, инцидент, аварийный режим, резервная модель, ФИО, хранение, ротация |
| [docs/tasks/OPS_DOCS/](tasks/OPS_DOCS/) | Задание: инструкция по эксплуатации | OPERATIONS, runbook |
| [docs/tasks/README/](tasks/README/) | Итоговый README: разделы по ТЗ, проверка утверждений по коду | README, ограничения, 500 заявок, стоимость, инъекции, сбои |
