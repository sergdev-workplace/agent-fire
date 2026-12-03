"""Промпт извлечения фактов: загрузка версии из `prompts/`, сборка сообщений для модели.

Версия промпта — имя файла (`extract_v1`). Старые версии не правятся (AGENTS.md §2.10);
sha256 итогового системного сообщения пишется в журнал, чтобы через месяц восстановить,
что именно видела модель.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date

from fire_permit.models import Facts
from fire_permit.paths import find_resource

DEFAULT_PROMPT = "extract_v1"
PLACEHOLDERS = ("{{WORK_DATE}}", "{{SCHEMA}}")
OPEN_TAG, CLOSE_TAG = "<заявка>", "</заявка>"


class PromptError(ValueError):
    pass


@dataclass(frozen=True)
class Prompt:
    version: str
    template: str

    def render_system(self, work_date: date) -> str:
        schema = json.dumps(Facts.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
        return self.template.replace("{{WORK_DATE}}", work_date.strftime("%d.%m.%Y")).replace(
            "{{SCHEMA}}", schema
        )


def load_prompt(version: str = DEFAULT_PROMPT) -> Prompt:
    if not version.replace("_", "").isalnum():
        raise PromptError(f"недопустимое имя версии промпта: {version!r}")
    path = find_resource("prompts", env_var="PROMPTS_DIR") / f"{version}.md"
    try:
        template = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PromptError(f"не удалось прочитать промпт {path}: {exc}") from exc
    missing = [p for p in PLACEHOLDERS if p not in template]
    if missing:
        raise PromptError(f"в промпте {path} нет подстановок: {', '.join(missing)}")
    return Prompt(version=version, template=template)


def neutralize(text: str) -> str:
    """Заявка не может закрыть разделитель и «выйти» из блока данных: угловые скобки заменяются."""
    return text.replace("<", "‹").replace(">", "›")


def build_messages(prompt: Prompt, request_text: str, work_date: date) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": prompt.render_system(work_date)},
        {
            "role": "user",
            "content": f"{OPEN_TAG}\n{neutralize(request_text)}\n{CLOSE_TAG}\n\n"
            "Извлеки факты из заявки выше. Ответ — только JSON по схеме.",
        },
    ]


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
