"""Несколько OpenAI-совместимых endpoints: модель выбирается как `модель@endpoint`.

Без `@endpoint` всё как раньше — `LLM_BASE_URL` и `LLM_API_KEY`. Именованные endpoints описаны
в `config/endpoints.yaml`: адрес и ИМЯ переменной окружения с ключом (самих ключей в файле нет).
Файл читается только когда в имени модели есть `@`, поэтому запуск по контракту от него не зависит.

`@` бывает и в именах моделей (`claude-x@20250514` у Vertex), поэтому суффикс считается
endpoint, только если похож на имя (начинается с буквы); неизвестное имя — ошибка, а не тихий
запрос не туда.
"""

from __future__ import annotations

import dataclasses
import os
import re
from collections.abc import Mapping
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from fire_permit.paths import ResourceNotFoundError, find_resource
from fire_permit.settings import Settings, SettingsError, read_env_value

ENDPOINTS_FILE = "config/endpoints.yaml"
_NAME_RE = re.compile(r"^[A-Za-z][\w-]*$")


class EndpointError(ValueError):
    """Ошибка конфигурации endpoints: файл не читается, неизвестное имя."""


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    base_url: str
    api_key_env: str

    @field_validator("base_url")
    @classmethod
    def _http(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError("ожидался адрес http(s)://")
        return v

    @field_validator("api_key_env")
    @classmethod
    def _env_name(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", v):
            raise ValueError("ожидалось имя переменной окружения, например OPENAI_API_KEY")
        return v


class _File(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoints: dict[str, Endpoint] = {}

    @field_validator("endpoints")
    @classmethod
    def _names(cls, v: dict[str, Endpoint]) -> dict[str, Endpoint]:
        bad = [n for n in v if not _NAME_RE.match(n)]
        if bad:
            raise ValueError(f"недопустимые имена endpoints: {', '.join(bad)}")
        return v


def load_endpoints(path: str | Path | None = None) -> dict[str, Endpoint]:
    if path is None:
        try:
            path = find_resource(ENDPOINTS_FILE, env_var="ENDPOINTS_PATH")
        except ResourceNotFoundError:
            return {}
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return _File.model_validate(raw).endpoints
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise EndpointError(f"не удалось прочитать {path}: {exc}") from exc


def split_model(spec: str, endpoints: Mapping[str, Endpoint]) -> tuple[str, str | None]:
    """`gpt-5.5@openai` → (`gpt-5.5`, `openai`); без endpoint → (spec, None)."""
    model, sep, name = spec.rpartition("@")
    if not sep or not model or not _NAME_RE.match(name):
        return spec, None
    if name not in endpoints:
        known = ", ".join(sorted(endpoints)) or "нет (config/endpoints.yaml)"
        raise EndpointError(f"неизвестный endpoint {name!r} в {spec!r}; известные: {known}")
    return model, name


def settings_for(
    spec: str,
    *,
    env: Mapping[str, str] | None = None,
    endpoints: Mapping[str, Endpoint] | None = None,
) -> Settings:
    """Настройки для `модель` (endpoint из LLM_*) или `модель@endpoint`."""
    env = os.environ if env is None else env
    if "@" not in spec:
        return Settings.from_env({**env, "LLM_MODEL": spec})
    endpoints = load_endpoints() if endpoints is None else endpoints
    model, name = split_model(spec, endpoints)
    if name is None:
        return Settings.from_env({**env, "LLM_MODEL": model})
    endpoint = endpoints[name]
    key = read_env_value(env, endpoint.api_key_env)
    if not key:
        raise SettingsError(
            f"не задана переменная окружения {endpoint.api_key_env} (ключ endpoint {name!r})"
        )
    settings = Settings.from_env(
        {**env, "LLM_BASE_URL": endpoint.base_url, "LLM_API_KEY": key, "LLM_MODEL": model}
    )
    return dataclasses.replace(settings, endpoint=name)


def model_label(model: str, settings: Settings | None) -> str:
    """Имя модели для отчёта и консоли: с `@endpoint`, если он не основной."""
    endpoint = settings.endpoint if settings is not None else ""
    return f"{model}@{endpoint}" if endpoint else model
