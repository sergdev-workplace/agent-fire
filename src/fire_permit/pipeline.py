"""Конвейер одной заявки: guard → извлечение фактов моделью → движок правил → решение.

`Agent.decide()` не бросает исключений и не допускает при сбое: любая проблема даёт
ЭСКАЛИРОВАТЬ с причиной. `Outcome` содержит всё для журнала решений.
"""

from __future__ import annotations

import os
import time
import traceback
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from fire_permit.endpoints import settings_for
from fire_permit.extraction import Extraction, extract_facts
from fire_permit.llm import LLMClient, OpenAICompatibleClient
from fire_permit.logic.decision import evaluate, failure_evaluation
from fire_permit.models import Decision, Evaluation, Regulation
from fire_permit.prompts import DEFAULT_PROMPT, Prompt, load_prompt, sha256
from fire_permit.regulation import load_regulation
from fire_permit.settings import Settings, SettingsError, read_env_value


@dataclass
class Outcome:
    request_id: str
    text: Any  # как пришло на вход (может быть не строкой — тогда это и есть причина сбоя)
    decision: Decision
    evaluation: Evaluation
    stage: str  # guard | llm | rules | done | internal_error
    started_at: str
    duration_s: float
    model_requested: str | None
    prompt_version: str
    prompt_sha256: str | None
    regulation_version: str
    work_date: date
    regulation_sha256: str | None = None
    extraction: Extraction | None = None
    error: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


class Agent:
    def __init__(
        self,
        *,
        regulation: Regulation,
        prompt: Prompt,
        client: LLMClient | None,
        settings: Settings | None = None,
        client_error: str | None = None,
    ) -> None:
        self.regulation = regulation
        self.prompt = prompt
        self.client = client
        self.client_error = client_error or "модель не настроена"
        self.settings = settings
        self.regulation_sha256 = sha256(regulation.model_dump_json())
        self.max_request_chars = settings.max_request_chars if settings else 4000
        self.schema_retries = settings.schema_retries if settings else 1
        self.max_output_tokens = settings.max_output_tokens if settings else 4000

    @classmethod
    def from_env(cls, *, prompt_version: str = DEFAULT_PROMPT, model: str | None = None) -> Agent:
        """Регламент и промпт обязательны (ошибка — сразу). Без настроек модели агент
        работает, но каждую заявку эскалирует с причиной.

        `model` — вместо `LLM_MODEL`; `модель@endpoint` — другой OpenAI-совместимый endpoint
        из `config/endpoints.yaml` (тоже работает и в самом `LLM_MODEL`)."""
        regulation = load_regulation()
        prompt = load_prompt(prompt_version)
        spec = model or read_env_value(os.environ, "LLM_MODEL")
        try:
            settings = settings_for(spec) if spec else Settings.from_env()
        except SettingsError as exc:
            return cls(regulation=regulation, prompt=prompt, client=None, client_error=str(exc))
        return cls(
            regulation=regulation,
            prompt=prompt,
            client=OpenAICompatibleClient(settings),
            settings=settings,
        )

    def decide(self, request_id: str, text: Any, *, work_date: date | None = None) -> Outcome:
        started = time.perf_counter()
        started_at = datetime.now(UTC).isoformat(timespec="seconds")
        work = work_date or self.regulation.work_date
        prompt_hash: str | None = None
        extraction: Extraction | None = None
        stage = "guard"

        def finish(evaluation: Evaluation, stage: str, error: str | None = None) -> Outcome:
            return Outcome(
                request_id=request_id,
                text=text,
                decision=evaluation.to_decision(request_id),
                evaluation=evaluation,
                stage=stage,
                started_at=started_at,
                duration_s=round(time.perf_counter() - started, 3),
                model_requested=getattr(self.client, "model", None),
                prompt_version=self.prompt.version,
                prompt_sha256=prompt_hash,
                regulation_version=self.regulation.version,
                work_date=work,
                regulation_sha256=self.regulation_sha256,
                extraction=extraction,
                error=error,
            )

        try:
            if text is None:
                reason = "в заявке нет текста (поле text отсутствует или пустое)"
                return finish(failure_evaluation(reason, ["текст заявки"]), stage, reason)
            if not isinstance(text, str):
                reason = f"текст заявки не строка (получено: {type(text).__name__})"
                return finish(failure_evaluation(reason, ["текст заявки"]), stage, reason)
            if not text.strip():
                reason = "заявка пустая"
                return finish(failure_evaluation(reason, ["текст заявки"]), stage, reason)
            if len(text) > self.max_request_chars:
                reason = (
                    f"заявка слишком длинная ({len(text)} символов при пределе "
                    f"{self.max_request_chars}) — автоматически не проверяется"
                )
                return finish(failure_evaluation(reason), stage, reason)
            if self.client is None:
                reason = f"модель недоступна — {self.client_error}"
                return finish(failure_evaluation(reason), stage, reason)

            stage = "llm"
            prompt_hash = sha256(self.prompt.render_system(work))
            extraction = extract_facts(
                text,
                client=self.client,
                prompt=self.prompt,
                work_date=work,
                schema_retries=self.schema_retries,
                max_tokens=self.max_output_tokens,
            )
            if extraction.facts is None:
                reason = extraction.error or "модель не вернула факты"
                return finish(failure_evaluation(reason), stage, reason)

            stage = "rules"
            evaluation = evaluate(extraction.facts, self.regulation, work_date=work)
            return finish(evaluation, "done")
        except Exception as exc:  # последний рубеж: агент не падает и не допускает
            reason = f"внутренняя ошибка агента на этапе {stage}: {type(exc).__name__}: {exc}"
            outcome = finish(failure_evaluation(reason), "internal_error", reason)
            outcome.details["traceback"] = traceback.format_exc(limit=8)
            return outcome
