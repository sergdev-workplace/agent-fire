"""Сводка по журналу (`journal stats`): решения, сбои по причинам, время, токены, стоимость."""

import io
import json
from pathlib import Path

import pytest

from fire_permit.cli import main
from fire_permit.eval import Price
from fire_permit.journal import Journal, JournalRecord, record_from_outcome
from fire_permit.journal_stats import compute_stats, failure_category, format_stats
from fire_permit.llm import LLMError
from fire_permit.pipeline import Agent
from fire_permit.prompts import load_prompt
from fire_permit.settings import Settings

from factories import REGULATION
from fakes import ANSWER_1, ANSWER_8_FOOLED, TEXT_1, TEXT_8, FakeLLM

SETTINGS = Settings(base_url="http://llm.test/v1", api_key="sk-test-0000", model="fake-model")
PRICES = {"fake-model": Price(input_per_1m=1.0, output_per_1m=10.0)}


def agent(*outcomes: object, client: bool = True) -> Agent:
    if not client:
        return Agent(
            regulation=REGULATION, prompt=load_prompt(), client=None, client_error="нет ключа"
        )
    llm = FakeLLM(*outcomes)  # type: ignore[arg-type]
    return Agent(regulation=REGULATION, prompt=load_prompt(), client=llm, settings=SETTINGS)


def rec(a: Agent, request_id: str, text: object, run: str = "run1") -> JournalRecord:
    return record_from_outcome(a.decide(request_id, text), run)


@pytest.mark.parametrize(
    ("make", "expected"),
    [
        (lambda: rec(agent(ANSWER_1), "1", TEXT_1), None),
        (lambda: rec(agent(), "e", ""), "input"),
        (lambda: rec(agent(), "n", None), "input"),
        (lambda: rec(agent(), "l", "x" * 50_000), "too_long"),
        (lambda: rec(agent(client=False), "c", TEXT_1), "not_configured"),
        (lambda: rec(agent(LLMError("timeout", "нет ответа")), "t", TEXT_1), "llm_timeout"),
        (lambda: rec(agent(LLMError("rate_limit", "429")), "r", TEXT_1), "llm_rate_limit"),
        (lambda: rec(agent(LLMError("http_503", "x")), "h", TEXT_1), "llm_http"),
        (lambda: rec(agent(LLMError("weird", "x")), "w", TEXT_1), "llm_other"),
        (lambda: rec(agent("мусор", "мусор"), "g", TEXT_1), "bad_output"),
    ],
)
def test_failure_category(make, expected) -> None:  # type: ignore[no-untyped-def]
    assert failure_category(make()) == expected


def test_compute_stats_counts_decisions_failures_and_cost() -> None:
    records = [
        rec(agent(ANSWER_1), "1", TEXT_1, run="a"),  # ДОПУСТИТЬ
        rec(agent("мусор", ANSWER_8_FOOLED), "8", TEXT_8, run="a"),  # ЭСКАЛИРОВАТЬ по существу
        rec(agent(LLMError("timeout", "нет")), "x", TEXT_1, run="b"),  # сбой
        rec(agent(), "e", "", run="b"),  # пустая
    ]
    s = compute_stats(records, PRICES)
    assert (s.records, s.runs) == (4, 2)
    assert s.decisions["ДОПУСТИТЬ"] == 1 and s.decisions["ЭСКАЛИРОВАТЬ"] == 3
    assert dict(s.failures) == {"llm_timeout": 1, "input": 1}
    assert s.share(s.failed) == 0.5
    assert "П7" in s.escalated_by  # заявка 8: инструкция системе
    assert s.corrected_by_code == 1  # код поправил injection_suspected
    tokens = sum(r.tokens[0] for r in records), sum(r.tokens[1] for r in records)
    assert (s.prompt_tokens, s.completion_tokens) == tokens
    assert s.cost == pytest.approx((tokens[0] * 1.0 + tokens[1] * 10.0) / 1e6)
    assert s.latency_p50_s is not None
    text = format_stats(s)
    assert "модель не ответила вовремя [llm_timeout]: 1" in text and "ДОПУСТИТЬ: 1 (25 %)" in text


def test_unpriced_model_is_reported_not_guessed() -> None:
    s = compute_stats([rec(agent(ANSWER_1), "1", TEXT_1)], prices={})
    assert s.cost is None and s.cost_unpriced_models == ["fake-model"]


def test_empty_stats() -> None:
    assert format_stats(compute_stats([])) == "Записей в журнале нет."


def write_journal(directory: Path) -> None:
    ok = agent(ANSWER_1, ANSWER_1)
    j = Journal(directory, run_id="20261015T080000Z-aaaa")
    j.write(ok.decide("1", TEXT_1))
    j.write(agent(LLMError("timeout", "нет")).decide("2", TEXT_1))
    j2 = Journal(directory, run_id="20261016T080000Z-bbbb")
    j2.write(ok.decide("3", TEXT_1))


def stats_cli(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(["journal", "stats", *args], out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_cli_json_and_filters(tmp_path: Path) -> None:
    write_journal(tmp_path)
    code, out, _ = stats_cli("--journal", str(tmp_path), "--json", "--prices", "")
    data = json.loads(out)
    assert code == 0 and data["records"] == 3 and data["failures"] == {"llm_timeout": 1}
    assert data["failure_share"] == pytest.approx(1 / 3, abs=1e-4)
    _, out, _ = stats_cli("--journal", str(tmp_path), "--json", "--run", "20261016T080000Z-bbbb")
    assert json.loads(out)["records"] == 1


def test_cli_since_filter(tmp_path: Path) -> None:
    write_journal(tmp_path)
    future = "2999-01-01"
    _, out, _ = stats_cli("--journal", str(tmp_path), "--json", "--since", future)
    assert json.loads(out)["records"] == 0


def test_cli_alert_threshold(tmp_path: Path) -> None:
    write_journal(tmp_path)
    code, _, err = stats_cli("--journal", str(tmp_path), "--max-failure-share", "0.2")
    assert code == 1 and "ТРЕВОГА" in err
    code, _, _ = stats_cli("--journal", str(tmp_path), "--max-failure-share", "0.5")
    assert code == 0


def test_cli_missing_journal_dir(tmp_path: Path) -> None:
    code, _, err = stats_cli("--journal", str(tmp_path / "nope"))
    assert code == 1 and "не найден" in err


def test_cli_rejects_bad_threshold(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        stats_cli("--journal", str(tmp_path), "--max-failure-share", "1.5")
