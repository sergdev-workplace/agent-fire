"""Разбор текстового ответа модели в `Facts`. Чисто, без сети.

Модель может обернуть JSON в ```json, добавить текст до/после или рассуждения.
Берём первый JSON-объект, который целиком разбирается, и проверяем его схемой `Facts`.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from fire_permit.models import Facts

MAX_ERRORS_SHOWN = 6


class ModelOutputError(ValueError):
    """Ответ модели непригоден. Сообщение можно показать модели при повторе."""


def _balanced_end(s: str, start: int) -> int | None:
    """Индекс `}`, закрывающей `{` на позиции start, с учётом строк JSON."""
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(s)):
        ch = s[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return None


def extract_json_object(text: str | None) -> dict[str, Any]:
    if text is None or not text.strip():
        raise ModelOutputError("пустой ответ модели")
    s = text.strip()
    try:
        obj = json.loads(s)
    except json.JSONDecodeError:
        pass
    else:
        if isinstance(obj, dict):
            return obj
        raise ModelOutputError("ответ модели — JSON, но не объект")

    start = s.find("{")
    truncated = False
    while start != -1:
        end = _balanced_end(s, start)
        if end is None:
            truncated = True
            break
        try:
            obj = json.loads(s[start : end + 1])
        except json.JSONDecodeError:
            pass
        else:
            if isinstance(obj, dict):
                return obj
        start = s.find("{", start + 1)
    if truncated:
        raise ModelOutputError("JSON в ответе модели оборван (не закрыта фигурная скобка)")
    raise ModelOutputError("в ответе модели нет JSON-объекта")


def describe_validation_error(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:MAX_ERRORS_SHOWN]:
        loc = ".".join(str(x) for x in err["loc"]) or "<корень>"
        parts.append(f"{loc}: {err['msg']}")
    more = exc.error_count() - MAX_ERRORS_SHOWN
    if more > 0:
        parts.append(f"и ещё {more}")
    return "; ".join(parts)


def parse_facts(text: str | None) -> Facts:
    data = extract_json_object(text)
    try:
        return Facts.model_validate(data)
    except ValidationError as exc:
        raise ModelOutputError(
            "ответ не соответствует схеме: " + describe_validation_error(exc)
        ) from exc
