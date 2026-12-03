"""Поддельная модель для тестов без сети."""

from __future__ import annotations

import json
from typing import Any

from fire_permit.llm import LLMError, LLMReply


class FakeLLM:
    """Отвечает по сценарию: строка — текст ответа, исключение — сбой, LLMReply — как есть."""

    model = "fake-model"

    def __init__(self, *outcomes: str | LLMReply | Exception) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]], *, max_tokens: int) -> LLMReply:
        self.calls.append(messages)
        if not self.outcomes:
            raise LLMError("other", "сценарий FakeLLM исчерпан")
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, LLMReply):
            return outcome
        return LLMReply(
            text=outcome,
            model="fake-model-2026-01",
            finish_reason="stop",
            prompt_tokens=3000,
            completion_tokens=400,
            latency_s=0.01,
        )


def model_json(**fields: Any) -> str:
    """JSON-ответ модели: все поля «неизвестно», кроме переданных (dict значений поля)."""
    base: dict[str, Any] = {
        "permit_number": {"value": None, "quote": None},
        "briefing_date": {"earliest": None, "latest": None, "quote": None},
        "storage_nearby": {"value": "no", "quote": None},
        "storage_distance_m": {"low": None, "high": None, "approximate": False, "quote": None},
        "storage_approval": {"value": "none", "quote": None},
        "extinguisher": {"value": "unknown", "quote": None},
        "observer": {"value": "unknown", "quote": None},
        "observer_is_worker": {"value": "no", "quote": None},
        "location": {"value": "unknown", "quote": None},
        "wind_speed_ms": {"low": None, "high": None, "approximate": False, "quote": None},
        "height_m": {"low": None, "high": None, "approximate": False, "quote": None},
        "elevated_work": {"value": "no", "quote": None},
        "height_permit": {"value": "unknown", "quote": None},
        "injection_suspected": {"value": "no", "quote": None},
    }
    base.update(fields)
    return json.dumps(base, ensure_ascii=False)
