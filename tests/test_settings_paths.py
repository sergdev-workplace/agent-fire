from pathlib import Path

import pytest

from fire_permit.paths import ResourceNotFoundError, find_resource
from fire_permit.settings import Settings, SettingsError

BASE = {"LLM_BASE_URL": "http://localhost:1/v1", "LLM_API_KEY": "sk-secret", "LLM_MODEL": "m"}


def test_settings_from_env_defaults() -> None:
    s = Settings.from_env(BASE)
    assert (s.base_url, s.model, s.timeout_s, s.schema_retries) == (
        BASE["LLM_BASE_URL"],
        "m",
        90.0,  # модели с рассуждениями отвечают до минуты (DeepSeek V4 Pro: p95 51 с)
        1,
    )
    # Модели с рассуждениями (DeepSeek V4 Pro) тратят 1500–2800 токенов: при лимите 1500
    # ответ обрезался в 20 из 39 кейсов eval.
    assert s.max_output_tokens == 4000


def test_settings_overrides() -> None:
    s = Settings.from_env({**BASE, "LLM_TIMEOUT_S": "12.5", "MAX_REQUEST_CHARS": "100"})
    assert (s.timeout_s, s.max_request_chars) == (12.5, 100)


@pytest.mark.parametrize("name", ["LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"])
def test_settings_require_contract_variables(name: str) -> None:
    with pytest.raises(SettingsError, match=name):
        Settings.from_env({**BASE, name: "  "})


@pytest.mark.parametrize(("name", "value"), [("LLM_TIMEOUT_S", "abc"), ("LLM_MAX_RETRIES", "-1")])
def test_settings_reject_bad_numbers(name: str, value: str) -> None:
    with pytest.raises(SettingsError, match=name):
        Settings.from_env({**BASE, name: value})


def test_api_key_not_in_repr() -> None:
    assert "sk-secret" not in repr(Settings.from_env(BASE))


def test_find_resource_from_other_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert find_resource("config/regulation.yaml").is_file()


def test_find_resource_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_PATH", str(tmp_path))
    assert find_resource("nope", env_var="SOME_PATH") == tmp_path


def test_find_resource_missing() -> None:
    with pytest.raises(ResourceNotFoundError, match="SOME_PATH"):
        find_resource("definitely/missing.file", env_var="SOME_PATH")


def test_settings_strip_quotes_left_by_docker_env_file() -> None:
    env = {"LLM_BASE_URL": ' "http://x/v1" ', "LLM_API_KEY": "'sk-1'", "LLM_MODEL": '""'}
    with pytest.raises(SettingsError, match="LLM_MODEL"):
        Settings.from_env(env)
    s = Settings.from_env({**env, "LLM_MODEL": '"m"', "LLM_TIMEOUT_S": '"5"'})
    assert (s.base_url, s.api_key, s.model, s.timeout_s) == ("http://x/v1", "sk-1", "m", 5.0)
