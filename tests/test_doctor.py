"""`check`: готовность окружения. Без сети — модель подменяется."""

import io
from pathlib import Path

import pytest

from fire_permit.cli import main
from fire_permit.doctor import SAMPLE_TEXT, format_checks, run_checks
from fire_permit.llm import LLMError
from fire_permit.prompts import DEFAULT_PROMPT

from fakes import ANSWER_1, ANSWER_7, TEXT_1, FakeLLM

KEY = "sk-doctor-secret-123456"
ENV = {"LLM_BASE_URL": "https://user:pw@llm.test/v1?k=1", "LLM_API_KEY": KEY, "LLM_MODEL": "m1"}


def statuses(results) -> dict[str, str]:  # type: ignore[no-untyped-def]
    return {r.name: r.status for r in results}


def test_sample_is_request_1() -> None:
    assert SAMPLE_TEXT == TEXT_1  # тестовый ответ ANSWER_1 цитирует именно её


def test_all_ok_and_key_not_printed(tmp_path: Path) -> None:
    results = run_checks(
        prompt_version=DEFAULT_PROMPT, journal=tmp_path / "j", env=ENV, client=FakeLLM(ANSWER_1)
    )
    assert set(statuses(results).values()) == {"ok"}
    text = format_checks(results)
    assert "Готово к работе." in text and "пробная заявка → ДОПУСТИТЬ" in text
    assert KEY not in text and "user:pw" not in text and "k=1" not in text
    assert not list((tmp_path / "j").iterdir())  # пробный файл убран


def test_missing_settings_skip_model_call() -> None:
    results = run_checks(prompt_version=DEFAULT_PROMPT, env={}, client=FakeLLM(ANSWER_1))
    s = statuses(results)
    assert s["настройки модели"] == "fail" and s["модель"] == "skip"
    assert "LLM_API_KEY" in format_checks(results) and "Не готово" in format_checks(results)


def test_model_unreachable_fails() -> None:
    results = run_checks(
        prompt_version=DEFAULT_PROMPT, env=ENV, client=FakeLLM(LLMError("auth", "ключ отвергнут"))
    )
    model = next(r for r in results if r.name == "модель")
    assert model.status == "fail" and "ключ отвергнут" in model.detail


def test_model_that_breaks_schema_fails() -> None:
    results = run_checks(prompt_version=DEFAULT_PROMPT, env=ENV, client=FakeLLM("мусор", "мусор"))
    assert statuses(results)["модель"] == "fail"


def test_model_with_wrong_facts_fails() -> None:
    # ответ для другой заявки: цитаты не находятся в тексте → факты неизвестны → не ДОПУСТИТЬ
    results = run_checks(prompt_version=DEFAULT_PROMPT, env=ENV, client=FakeLLM(ANSWER_7))
    model = next(r for r in results if r.name == "модель")
    assert model.status == "fail" and "вместо ДОПУСТИТЬ" in model.detail


def test_offline_and_unwritable_journal(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    results = run_checks(prompt_version=DEFAULT_PROMPT, journal=blocker, env=ENV, offline=True)
    s = statuses(results)
    assert s["модель"] == "skip" and s["журнал"] == "fail"


def test_unknown_prompt_version() -> None:
    results = run_checks(prompt_version="extract_v999", env=ENV, offline=True)
    assert statuses(results)["промпт"] == "fail"


def test_cli_exit_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    out = io.StringIO()
    assert main(["check", "--offline", "--env-file", ""], out=out, err=io.StringIO()) == 0
    assert KEY not in out.getvalue()
    monkeypatch.delenv("LLM_API_KEY")
    assert main(["check", "--offline", "--env-file", ""], out=io.StringIO(), err=io.StringIO()) == 1
