"""Журнал решений: запись, снимок запуска, секреты, чтение и сводка. Без сети."""

import json
from pathlib import Path

import pytest

from fire_permit.journal import (
    MAX_TEXT_CHARS,
    Journal,
    JournalError,
    JournalRecord,
    find_records,
    format_record,
    iter_records,
    load_meta,
    record_from_outcome,
    scrub_url,
)
from fire_permit.llm import LLMError
from fire_permit.pipeline import Agent
from fire_permit.prompts import DEFAULT_PROMPT, load_prompt, sha256
from fire_permit.settings import Settings

from factories import ALL_RULES, REGULATION
from fakes import ANSWER_1, ANSWER_8_FOOLED, TEXT_1, TEXT_8, FakeLLM

SECRET = "sk-very-secret-key-123456"
SETTINGS = Settings(
    base_url="https://user:pass@llm.example/v1?api_key=abc", api_key=SECRET, model="fake-model"
)


def make_agent(*outcomes: object) -> Agent:
    llm = FakeLLM(*outcomes)  # type: ignore[arg-type]
    return Agent(regulation=REGULATION, prompt=load_prompt(), client=llm, settings=SETTINGS)


def test_record_contains_everything_for_a_dispute() -> None:
    out = make_agent("мусор", ANSWER_8_FOOLED).decide("8", TEXT_8)
    rec = record_from_outcome(out, "run1")
    assert rec.request.text == TEXT_8 and rec.request.sha256 == sha256(TEXT_8)
    assert rec.model_requested == "fake-model"
    assert rec.prompt_version == DEFAULT_PROMPT and rec.prompt_sha256
    assert rec.regulation_version == REGULATION.version and rec.regulation_sha256
    assert [a.error is None for a in rec.attempts] == [False, True]
    assert rec.attempts[0].raw_text == "мусор"
    assert rec.attempts[1].model == "fake-model-2026-01"
    assert rec.facts_from_model and rec.facts_verified
    assert rec.facts_from_model.injection_suspected.value == "no"  # так ответила модель
    assert rec.facts_verified.injection_suspected.value == "yes"  # так поправил код
    assert rec.verification_notes
    assert {t.rule_id for t in rec.rule_trace} == ALL_RULES
    assert rec.decision == out.decision
    assert rec.tokens == (6000, 800)


def test_failure_record_has_reason_and_no_facts() -> None:
    out = make_agent(LLMError("timeout", "нет ответа")).decide("2", TEXT_1)
    rec = record_from_outcome(out, "run1")
    assert rec.stage == "llm" and rec.error and "timeout" in rec.error
    assert rec.facts_from_model is None and rec.attempts[0].error
    assert rec.decision.decision == "ЭСКАЛИРОВАТЬ"


@pytest.mark.parametrize("text", [None, 42, ["список"]])
def test_non_string_input_is_journaled(text: object) -> None:
    rec = record_from_outcome(make_agent().decide("x", text), "run1")
    assert rec.request.type == type(text).__name__
    assert rec.request.text == repr(text) and rec.request.sha256 is None


def test_long_input_is_truncated_but_identified() -> None:
    text = "а" * (MAX_TEXT_CHARS + 10)
    rec = record_from_outcome(make_agent().decide("x", text), "run1")
    assert rec.request.truncated and rec.request.length == MAX_TEXT_CHARS + 10
    assert len(rec.request.text or "") == MAX_TEXT_CHARS
    assert rec.request.sha256 == sha256(text)


def test_journal_files_roundtrip(tmp_path: Path) -> None:
    agent = make_agent(ANSWER_1, ANSWER_8_FOOLED)
    journal = Journal.for_agent(tmp_path / "journal", agent, run_id="r1")
    journal.write_meta(agent)
    journal.write(agent.decide("1", TEXT_1))
    journal.write(agent.decide("8", TEXT_8))

    lines = journal.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert "Иванов" in lines[0]  # кириллица без \u-экранирования
    records = list(iter_records(tmp_path / "journal"))
    assert [r.request.id for r in records] == ["1", "8"]
    assert all(r.run_id == "r1" for r in records)


def test_meta_snapshot_allows_reconstruction(tmp_path: Path) -> None:
    agent = make_agent()
    journal = Journal.for_agent(tmp_path, agent, run_id="r2")
    journal.write_meta(agent)
    meta = load_meta(tmp_path, "r2")
    assert meta is not None
    assert meta["system_prompt"] == agent.prompt.render_system(REGULATION.work_date)
    assert meta["prompt_sha256"] == sha256(meta["system_prompt"])
    assert meta["regulation"]["rules"][0]["id"] == "П1"
    assert meta["regulation_sha256"] == agent.regulation_sha256
    assert meta["settings"]["base_url"] == "https://llm.example/v1"
    assert "api_key" not in meta["settings"]
    # хэш промпта в записи совпадает с хэшем снимка
    rec = record_from_outcome(make_agent(ANSWER_1).decide("1", TEXT_1), "r2")
    assert rec.prompt_sha256 == meta["prompt_sha256"]


def test_secret_never_reaches_files(tmp_path: Path) -> None:
    agent = make_agent(LLMError("auth", f"bad key {SECRET}"), ANSWER_1)
    journal = Journal.for_agent(tmp_path, agent)
    journal.write_meta(agent)
    journal.write(agent.decide("1", TEXT_1))
    journal.write(agent.decide(SECRET, TEXT_1))  # даже если секрет пришёл во входе
    for file in tmp_path.iterdir():
        content = file.read_text(encoding="utf-8")
        assert SECRET not in content
        assert "user:pass" not in content and "api_key=abc" not in content


def test_meta_for_unconfigured_model(tmp_path: Path) -> None:
    agent = Agent(
        regulation=REGULATION, prompt=load_prompt(), client=None, client_error="нет ключа"
    )
    journal = Journal.for_agent(tmp_path, agent, run_id="r3")
    journal.write_meta(agent)
    meta = load_meta(tmp_path, "r3")
    assert meta and meta["model_configured"] is False and meta["model_error"] == "нет ключа"


def test_each_run_gets_own_file(tmp_path: Path) -> None:
    a, b = Journal(tmp_path), Journal(tmp_path)
    assert a.path != b.path and a.run_id != b.run_id


def test_corrupted_line_is_skipped(tmp_path: Path) -> None:
    agent = make_agent(ANSWER_1, ANSWER_1)
    journal = Journal(tmp_path, run_id="r4")
    journal.write(agent.decide("1", TEXT_1))
    with journal.path.open("a", encoding="utf-8") as fh:
        fh.write('{"run_id": "r4", "оборвано\n\n')
    journal.write(agent.decide("2", TEXT_1))
    errors: list[str] = []
    records = list(iter_records(tmp_path, on_error=errors.append))
    assert [r.request.id for r in records] == ["1", "2"]
    assert len(errors) == 1 and "r4" in errors[0]


def test_find_records_by_request_id(tmp_path: Path) -> None:
    agent = make_agent(ANSWER_1, ANSWER_1, ANSWER_1)
    for run in ("a", "b"):
        Journal(tmp_path, run_id=run).write(agent.decide("1", TEXT_1))
    Journal(tmp_path, run_id="c").write(agent.decide("2", TEXT_1))
    found = find_records(tmp_path, "1")
    assert [r.run_id for r in found] == ["a", "b"]
    assert find_records(tmp_path, "нет такой") == []


def test_format_record_is_readable() -> None:
    out = make_agent("мусор", ANSWER_8_FOOLED).decide("8", TEXT_8)
    text = format_record(record_from_outcome(out, "r5"))
    for fragment in (
        "Заявка 8 — ЭСКАЛИРОВАТЬ",
        "fake-model-2026-01",
        DEFAULT_PROMPT,
        "Попытки обращения к модели: 2",
        "ответ: мусор",
        "Код поправил факты модели",
        "П7: решает человек",
        "Не хватает",
    ):
        assert fragment in text, fragment


def test_record_schema_rejects_unknown_fields() -> None:
    out = make_agent(ANSWER_1).decide("1", TEXT_1)
    data = json.loads(record_from_outcome(out, "r").model_dump_json())
    data["extra"] = 1
    with pytest.raises(ValueError):
        JournalRecord.model_validate(data)


def test_unwritable_directory_raises_journal_error(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(JournalError):
        Journal(blocker / "journal")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://user:pw@host:8443/v1?key=1", "https://host:8443/v1"),
        ("http://localhost:11434/v1", "http://localhost:11434/v1"),
    ],
)
def test_scrub_url(url: str, expected: str) -> None:
    assert scrub_url(url) == expected
