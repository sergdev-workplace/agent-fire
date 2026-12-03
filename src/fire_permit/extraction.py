"""Извлечение фактов моделью: вызов, разбор, повтор при невалидном ответе, проверка по цитатам."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from fire_permit.llm import LLMClient, LLMError, LLMReply
from fire_permit.logic.evidence import verify_facts
from fire_permit.logic.model_output import ModelOutputError, parse_facts
from fire_permit.models import Facts
from fire_permit.prompts import Prompt, build_messages

_ECHO_LIMIT = 4000  # сколько неудачного ответа вернуть модели при повторе


@dataclass(frozen=True)
class Attempt:
    number: int
    reply: LLMReply | None
    error: str | None  # None — ответ принят


@dataclass
class Extraction:
    facts: Facts | None = None  # после проверки по цитатам — их видит движок правил
    raw_facts: Facts | None = None  # как вернула модель (прошли схему)
    notes: list[str] = field(default_factory=list)  # что код поправил в фактах модели
    attempts: list[Attempt] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.facts is not None


def extract_facts(
    text: str,
    *,
    client: LLMClient,
    prompt: Prompt,
    work_date: date,
    schema_retries: int = 1,
    max_tokens: int = 1500,
) -> Extraction:
    messages = build_messages(prompt, text, work_date)
    result = Extraction()
    last_error = ""
    for number in range(1, schema_retries + 2):
        try:
            reply = client.complete(messages, max_tokens=max_tokens)
        except LLMError as exc:
            # сетевые повторы уже сделал SDK; повторять здесь — только задерживать очередь
            result.attempts.append(Attempt(number, None, str(exc)))
            result.error = f"модель недоступна — {exc.kind}: {exc.message}"
            return result
        try:
            raw = parse_facts(reply.text)
        except ModelOutputError as exc:
            last_error = str(exc)
            if reply.finish_reason == "length":
                last_error += " (ответ обрезан по лимиту токенов)"
            result.attempts.append(Attempt(number, reply, last_error))
            messages = [
                *messages,
                {"role": "assistant", "content": (reply.text or "")[:_ECHO_LIMIT]},
                {
                    "role": "user",
                    "content": f"Ответ не принят: {last_error}. "
                    "Пришли заново только один JSON-объект строго по схеме "
                    "из системного сообщения.",
                },
            ]
            continue
        result.attempts.append(Attempt(number, reply, None))
        verified = verify_facts(raw, text, reference=work_date)
        result.raw_facts = raw
        result.facts = verified.facts
        result.notes = verified.notes
        return result
    result.error = (
        f"модель не дала ответ по схеме (попыток: {len(result.attempts)}), "
        f"последняя ошибка: {last_error}"
    )
    return result
