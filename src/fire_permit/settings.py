"""Настройки из переменных окружения. Ключ хранится только в памяти и не печатается."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

REQUIRED = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    base_url: str
    api_key: str = field(repr=False)
    model: str
    timeout_s: float = 90.0  # на один HTTP-запрос; модели с рассуждениями — до минуты
    max_retries: int = 2  # повторы SDK при сетевых ошибках, 429, 5xx
    schema_retries: int = 1  # повторы, если модель ответила невалидным JSON/схемой
    max_request_chars: int = 4000  # длиннее — без вызова модели, на человека
    max_output_tokens: int = 4000  # с запасом для моделей с рассуждениями
    endpoint: str = ""  # имя из config/endpoints.yaml; "" — основной (LLM_BASE_URL)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        missing = [name for name in REQUIRED if not read_env_value(env, name)]
        if missing:
            raise SettingsError(
                "не заданы переменные окружения: " + ", ".join(missing) + " (см. .env.example)"
            )
        return cls(
            base_url=read_env_value(env, "LLM_BASE_URL"),
            api_key=read_env_value(env, "LLM_API_KEY"),
            model=read_env_value(env, "LLM_MODEL"),
            timeout_s=_number(env, "LLM_TIMEOUT_S", 90.0, float, minimum=1),
            max_retries=_number(env, "LLM_MAX_RETRIES", 2, int, minimum=0),
            schema_retries=_number(env, "LLM_SCHEMA_RETRIES", 1, int, minimum=0),
            max_request_chars=_number(env, "MAX_REQUEST_CHARS", 4000, int, minimum=1),
            max_output_tokens=_number(env, "LLM_MAX_OUTPUT_TOKENS", 4000, int, minimum=100),
        )


def read_env_value(env: Mapping[str, str], name: str) -> str:
    """Значение без пробелов и без обрамляющих кавычек: `docker run --env-file` кавычки
    не снимает, и `LLM_API_KEY="sk-..."` иначе дошёл бы до API вместе с ними."""
    raw = env.get(name, "").strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1].strip()
    return raw


def _number[N: (int, float)](
    env: Mapping[str, str], name: str, default: N, kind: type[N], *, minimum: N
) -> N:
    raw = read_env_value(env, name)
    if not raw:
        return default
    try:
        value = kind(raw)
    except ValueError as exc:
        raise SettingsError(f"{name}={raw!r}: ожидалось число") from exc
    if value < minimum:
        raise SettingsError(f"{name}={raw!r}: должно быть не меньше {minimum}")
    return value
