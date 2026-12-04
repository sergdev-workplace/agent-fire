"""Клиент OpenAI-совместимого API (OpenAI, OpenRouter, vLLM, Ollama, LM Studio, …).

- явный таймаут и ограниченные повторы SDK (сеть, 429, 5xx);
- `temperature=0` и `response_format=json_object` — необязательные: если сервер их отвергает
  (400 с упоминанием параметра), запрос повторяется без них, и клиент это запоминает;
  `max_tokens` при отказе заменяется на `max_completion_tokens` (новые модели OpenAI);
- ошибки превращаются в `LLMError` с видом сбоя и очищенным от ключа сообщением.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import openai
from openai.types.chat import ChatCompletionMessageParam

from fire_permit.settings import Settings

_OPTIONAL = ("response_format", "temperature")
_MAX_MESSAGE = 300


class LLMError(RuntimeError):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.message = message


@dataclass(frozen=True)
class LLMReply:
    text: str | None
    model: str  # модель, которую назвал сервер (может отличаться от запрошенной)
    finish_reason: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_s: float
    request_params: dict[str, Any] = field(default_factory=dict)  # без сообщений и ключа


class LLMClient(Protocol):
    model: str

    def complete(self, messages: list[dict[str, str]], *, max_tokens: int) -> LLMReply: ...


def _scrub(message: str, secret: str) -> str:
    if secret:
        message = message.replace(secret, "***")
    message = re.sub(r"\b(sk|key|token)[-_][A-Za-z0-9_\-*]{6,}", r"\1-***", message)
    return message[:_MAX_MESSAGE]


class OpenAICompatibleClient:
    def __init__(self, settings: Settings, *, sdk_client: Any | None = None) -> None:
        self.model = settings.model
        self._secret = settings.api_key
        self._client = sdk_client or openai.OpenAI(
            base_url=settings.base_url,
            api_key=settings.api_key,
            timeout=settings.timeout_s,
            max_retries=settings.max_retries,
        )
        self._dropped: set[str] = set()
        self._tokens_param = "max_tokens"
        self._lock = threading.Lock()  # клиент общий для параллельных заявок

    def _params(self, max_tokens: int) -> dict[str, Any]:
        params: dict[str, Any] = {self._tokens_param: max_tokens}
        if "temperature" not in self._dropped:
            params["temperature"] = 0
        if "response_format" not in self._dropped:
            params["response_format"] = {"type": "json_object"}
        return params

    def _adapt_to_rejection(self, message: str, sent: dict[str, Any]) -> bool:
        """Сервер отверг параметр — убрать/заменить его. True, если есть что попробовать ещё.

        `sent` — параметры отвергнутого запроса. Если другой поток уже приспособил клиент
        (параметры теперь другие), просто повторяем с текущими: иначе поток «приспосабливал» бы
        уже приспособленное — отбрасывал лишнее или сдавался."""
        limit = sent.get("max_tokens", sent.get("max_completion_tokens", 0))
        with self._lock:
            if self._params(limit) != sent:
                return True
            return self._adapt_locked(message.lower())

    def _adapt_locked(self, text: str) -> bool:
        if self._tokens_param == "max_tokens" and "max_tokens" in text:
            self._tokens_param = "max_completion_tokens"
            return True
        named = [p for p in _OPTIONAL if p not in self._dropped and p in text]
        if named:
            self._dropped.update(named)
            return True
        remaining = [p for p in _OPTIONAL if p not in self._dropped]
        if remaining:  # параметр не назван — пробуем без всех необязательных
            self._dropped.update(remaining)
            return True
        return False

    def complete(self, messages: list[dict[str, str]], *, max_tokens: int) -> LLMReply:
        for _ in range(len(_OPTIONAL) + 2):
            params = self._params(max_tokens)
            started = time.perf_counter()
            try:
                response = self._client.chat.completions.create(
                    model=self.model,
                    messages=cast(list[ChatCompletionMessageParam], messages),
                    **params,
                )
            except openai.BadRequestError as exc:
                if self._adapt_to_rejection(str(exc), params):
                    continue
                raise LLMError("bad_request", _scrub(str(exc), self._secret)) from exc
            except openai.APITimeoutError as exc:
                raise LLMError("timeout", "модель не ответила за отведённое время") from exc
            except openai.APIConnectionError as exc:
                raise LLMError("connection", _scrub(str(exc), self._secret)) from exc
            except openai.RateLimitError as exc:
                raise LLMError("rate_limit", _scrub(str(exc), self._secret)) from exc
            except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
                raise LLMError("auth", "ключ API отвергнут сервером") from exc
            except openai.APIStatusError as exc:
                raise LLMError(f"http_{exc.status_code}", _scrub(str(exc), self._secret)) from exc
            except openai.OpenAIError as exc:
                raise LLMError("other", _scrub(str(exc), self._secret)) from exc
            return self._reply(response, time.perf_counter() - started, params)
        raise LLMError("bad_request", "сервер отверг запрос со всеми вариантами параметров")

    def _reply(self, response: Any, latency: float, params: dict[str, Any]) -> LLMReply:
        choices = getattr(response, "choices", None) or []
        choice = choices[0] if choices else None
        message = getattr(choice, "message", None)
        usage = getattr(response, "usage", None)
        return LLMReply(
            text=getattr(message, "content", None),
            model=str(getattr(response, "model", None) or self.model),
            finish_reason=getattr(choice, "finish_reason", None),
            prompt_tokens=getattr(usage, "prompt_tokens", None),
            completion_tokens=getattr(usage, "completion_tokens", None),
            latency_s=round(latency, 3),
            request_params=params,
        )
