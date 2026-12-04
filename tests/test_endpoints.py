"""Несколько OpenAI-совместимых endpoints: `модель@endpoint`, ключ из своей переменной."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from fire_permit.cli import main
from fire_permit.endpoints import (
    Endpoint,
    EndpointError,
    load_endpoints,
    model_label,
    settings_for,
    split_model,
)
from fire_permit.eval_runner import env_agent_factory
from fire_permit.journal import run_snapshot
from fire_permit.pipeline import Agent
from fire_permit.settings import SettingsError

REPO_ROOT = Path(__file__).resolve().parents[1]
EPS = {"openai": Endpoint(base_url="https://api.openai.com/v1", api_key_env="OPENAI_API_KEY")}
BASE_ENV = {"LLM_BASE_URL": "http://router.local/v1", "LLM_API_KEY": "k-main", "LLM_MODEL": "m1"}
FAKE_KEY = "sk-test-not-a-real-key"


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("gpt-5.5@openai", ("gpt-5.5", "openai")),
        ("ds/deepseek-v4-flash", ("ds/deepseek-v4-flash", None)),
        ("claude-x@20250514", ("claude-x@20250514", None)),  # @ в имени модели (Vertex)
        ("@openai", ("@openai", None)),
    ],
)
def test_split_model(spec: str, expected: tuple[str, str | None]) -> None:
    assert split_model(spec, EPS) == expected


def test_unknown_endpoint_is_an_error_not_a_silent_fallback() -> None:
    with pytest.raises(EndpointError, match="opneai"):
        split_model("gpt-5.5@opneai", EPS)


def test_settings_for_named_endpoint_uses_its_own_key_and_url() -> None:
    env = {"OPENAI_API_KEY": f'"{FAKE_KEY}"', "LLM_TIMEOUT_S": "120"}  # LLM_* не нужны
    s = settings_for("gpt-5.5@openai", env=env, endpoints=EPS)
    assert (s.base_url, s.api_key, s.model, s.endpoint) == (
        "https://api.openai.com/v1",
        FAKE_KEY,  # кавычки из --env-file сняты
        "gpt-5.5",
        "openai",
    )
    assert s.timeout_s == 120.0  # общие настройки — из LLM_*
    assert FAKE_KEY not in repr(s)


def test_settings_for_plain_model_keeps_main_endpoint() -> None:
    s = settings_for("m2", env=BASE_ENV, endpoints=EPS)
    assert (s.base_url, s.api_key, s.model, s.endpoint) == (
        "http://router.local/v1",
        "k-main",
        "m2",
        "",
    )


def test_missing_endpoint_key_names_the_variable() -> None:
    with pytest.raises(SettingsError, match="OPENAI_API_KEY"):
        settings_for("gpt-5.5@openai", env=BASE_ENV, endpoints=EPS)


def test_repo_endpoints_file_loads() -> None:
    eps = load_endpoints(REPO_ROOT / "config" / "endpoints.yaml")
    assert eps["openai"].api_key_env == "OPENAI_API_KEY"
    assert eps["openai"].base_url.startswith("https://")


@pytest.mark.parametrize(
    "body",
    [
        "endpoints:\n  x:\n    base_url: ftp://a\n    api_key_env: K\n",
        "endpoints:\n  x:\n    base_url: https://a\n    api_key_env: sk-123\n",  # ключ вместо имени
        "endpoints:\n  x:\n    base_url: https://a\n    api_key_env: K\n    api_key: sk\n",
        "endpoints: [",
    ],
)
def test_bad_endpoints_file(tmp_path: Path, body: str) -> None:
    path = tmp_path / "endpoints.yaml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(EndpointError):
        load_endpoints(path)


def test_model_label() -> None:
    s = settings_for("gpt-5.5@openai", env={"OPENAI_API_KEY": FAKE_KEY}, endpoints=EPS)
    assert model_label("gpt-5.5", s) == "gpt-5.5@openai"
    assert model_label("m1", None) == "m1"


def test_agent_from_env_switches_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    for k, v in BASE_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)
    agent = Agent.from_env(model="gpt-5.5@openai")
    assert agent.settings is not None and agent.settings.base_url == "https://api.openai.com/v1"
    assert agent.client is not None and agent.client.model == "gpt-5.5"
    snap = run_snapshot(agent, "run-x")
    assert snap["settings"]["endpoint"] == "openai"
    assert FAKE_KEY not in str(snap)

    monkeypatch.setenv("LLM_MODEL", "gpt-5.5@openai")  # переключение одной переменной
    assert Agent.from_env().settings.endpoint == "openai"  # type: ignore[union-attr]

    plain = env_agent_factory("extract_v2")("m2")
    assert plain.settings is not None and plain.settings.base_url == "http://router.local/v1"


def test_agent_without_endpoint_key_escalates_with_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    for k, v in BASE_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    agent = Agent.from_env(model="gpt-5.5@openai")
    assert agent.client is None and "OPENAI_API_KEY" in str(agent.client_error)


def test_cli_unknown_endpoint_is_config_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for k, v in BASE_ENV.items():
        monkeypatch.setenv(k, v)
    out, err = io.StringIO(), io.StringIO()
    argv = ["eval", "--models", "gpt-5.5@nowhere", "--report", "", "--env-file", "",
            "--journal", str(tmp_path / "j"), "--only", "1"]  # fmt: skip
    assert main(argv, out=out, err=err) == 2
    assert "nowhere" in err.getvalue()
