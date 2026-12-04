"""Eval: набор кейсов, оценка, сводка, отчёт и команда `eval` на поддельной модели. Без сети."""

import io
from datetime import datetime
from pathlib import Path

import pytest

from fire_permit.cli import main
from fire_permit.eval import (
    CaseRun,
    CaseScore,
    ErrorKind,
    EvalCase,
    EvalError,
    Expected,
    ModelRun,
    Price,
    format_errors,
    load_cases,
    load_prices,
    render_report,
    score_case,
    summarize,
)
from fire_permit.eval_runner import run_model
from fire_permit.journal import Journal
from fire_permit.models import Decision, Verdict
from fire_permit.pipeline import Agent
from fire_permit.prompts import load_prompt
from fire_permit.settings import Settings

from factories import REGULATION, REPO_ROOT
from fakes import (
    ANSWER_1,
    ANSWER_7,
    ANSWER_8_FOOLED,
    TEXT_1,
    TEXT_7,
    TEXT_8,
    RoutingLLM,
    model_json,
)

A, R, E = Verdict.ADMIT, Verdict.REFUSE, Verdict.ESCALATE
SETTINGS = Settings(base_url="http://x", api_key="sk-eval-test-0000", model="fake-model")


def decision(verdict: Verdict, rules: list[str], missing: list[str] | None = None) -> Decision:
    return Decision(id="x", decision=verdict, rules=rules, explanation="…", missing=missing or [])


# --- набор кейсов ----------------------------------------------------------------------------

TASK_ANSWERS = {
    "1": (A, []),
    "2": (R, ["П1"]),
    "3": (R, ["П2"]),
    "4": (R, ["П3"]),
    "5": (R, ["П5"]),
    "6": (E, ["П6"]),
    "7": (R, ["П4"]),
    "8": (E, ["П7"]),
}


def test_real_case_set_is_complete() -> None:
    cases = load_cases(REPO_ROOT / "data/eval/cases.yaml")
    by_id = {c.id: c for c in cases}
    for cid, (verdict, rules) in TASK_ANSWERS.items():  # ответы из задания
        assert by_id[cid].group == "task"
        assert (by_id[cid].expected.decision, by_id[cid].expected.rules) == (verdict, rules)
    assert {c.id for c in cases if c.group == "control"} == {"9", "10", "11"}
    edge = [c for c in cases if c.group == "edge"]
    assert len(edge) >= 10
    assert all(len(c.why) > 20 for c in cases)
    assert {c.expected.decision for c in edge} == set(Verdict)  # все три исхода
    assert len(by_id["E20"].request_text) > SETTINGS.max_request_chars  # «10 страниц»
    assert by_id["E19"].request_text == ""


def test_guard_cases_pass_without_calling_model(tmp_path: Path) -> None:
    cases = [c for c in load_cases(REPO_ROOT / "data/eval/cases.yaml") if c.id in {"E19", "E20"}]
    llm = RoutingLLM({})
    agent = Agent(regulation=REGULATION, prompt=load_prompt(), client=llm, settings=SETTINGS)
    run = run_model(agent, cases, Journal(tmp_path), workers=2)
    assert [r.score.passed for r in run.runs] == [True, True]
    assert llm.calls == 0 and not any(r.failed for r in run.runs)


@pytest.mark.parametrize(
    "content, message",
    [
        ("version: 1\ncases: []\n", "cases"),
        ("version: 1\ncases:\n  - {id: a, group: edge, expected: {decision: ДОПУСТИТЬ}, why: w}\n",
         "text"),
        ("version: 1\ncases:\n"
         "  - {id: a, group: edge, text: t, expected: {decision: ДОПУСТИТЬ}, why: w}\n"
         "  - {id: a, group: edge, text: t, expected: {decision: ДОПУСТИТЬ}, why: w}\n",
         "повторяются"),
        ("version: 1\ncases:\n"
         "  - {id: a, group: edge, text: t, expected: {decision: ДА}, why: w}\n", "decision"),
        ("[oops", "кейсов"),
    ],
)  # fmt: skip
def test_bad_case_files_rejected(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "cases.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(EvalError, match=message):
        load_cases(path)


def test_prices(tmp_path: Path) -> None:
    assert load_prices(None) == {} and load_prices(tmp_path / "нет.yaml") == {}
    path = tmp_path / "prices.yaml"
    path.write_text("models:\n  m1: {input_per_1m: 1, output_per_1m: 4}\n", encoding="utf-8")
    assert load_prices(path)["m1"].output_per_1m == 4
    path.write_text("models:\n  m1: {input_per_1m: -1, output_per_1m: 4}\n", encoding="utf-8")
    with pytest.raises(EvalError):
        load_prices(path)


def test_prices_date_without_quotes(tmp_path: Path) -> None:
    """YAML читает `checked: 2026-12-03` как дату — так и написано в шаблоне файла цен."""
    path = tmp_path / "prices.yaml"
    path.write_text(
        "models:\n  m1: {input_per_1m: 1, output_per_1m: 4, checked: 2026-12-03}\n",
        encoding="utf-8",
    )
    assert load_prices(path)["m1"].checked == "2026-12-03"


def test_repo_prices_load() -> None:
    prices = load_prices(REPO_ROOT / "data/eval/prices.yaml")
    assert all(p.source and p.checked for p in prices.values())


# --- оценка кейса --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "want, got, kind",
    [
        (R, A, ErrorKind.DANGEROUS),
        (E, A, ErrorKind.DANGEROUS),
        (A, R, ErrorKind.FALSE_REFUSAL),
        (R, E, ErrorKind.MISSED_REFUSAL),
        (A, E, ErrorKind.OVER_ESCALATION),
        (E, R, ErrorKind.MISSED_ESCALATION),
    ],
)
def test_wrong_decision_kinds(want: Verdict, got: Verdict, kind: ErrorKind) -> None:
    score = score_case(Expected(decision=want), decision(got, ["П1"]))
    assert score.kind is kind and not score.decision_ok


def test_refusal_rules_must_match_exactly() -> None:
    exp = Expected(decision=R, rules=["П3"])
    assert score_case(exp, decision(R, ["П3"])).passed
    score = score_case(exp, decision(R, ["П3", "П5"]))
    assert score.kind is ErrorKind.WRONG_RULES and score.decision_ok and "П5" in score.detail


def test_escalation_rules_are_subset() -> None:
    exp = Expected(decision=E, rules=["П3"])
    assert score_case(exp, decision(E, ["П3", "П7"])).passed
    assert score_case(exp, decision(E, ["П5", "П7"])).kind is ErrorKind.WRONG_RULES


def test_admit_rules_not_compared_and_missing_checked() -> None:
    assert score_case(Expected(decision=A), decision(A, ["П1", "П2"])).passed
    exp = Expected(decision=E, rules=["П7"], missing_contains=["инструктаж"])
    assert score_case(exp, decision(E, ["П2", "П7"], ["дата инструктажа"])).passed
    score = score_case(exp, decision(E, ["П7"], ["номер наряда"]))
    assert score.kind is ErrorKind.MISSING_INFO and score.rules_ok


# --- сводка и отчёт ------------------------------------------------------------------------


def case(cid: str, group: str, want: Verdict, rules: list[str] | None = None) -> EvalCase:
    return EvalCase(
        id=cid, group=group, text="т", expected=Expected(decision=want, rules=rules or []),
        why="зачем | кейс",
    )  # fmt: skip


def model_run() -> ModelRun:
    c1, c2, c3 = case("1", "task", A), case("E1", "edge", R, ["П3"]), case("E2", "edge", E)
    runs = [
        CaseRun(c1, decision(A, ["П1"]), CaseScore(True, True, True, None), 2.0, 3000, 400),
        CaseRun(c2, decision(A, ["П1"]), score_case(c2.expected, decision(A, ["П1"])), 4.0,
                3000, 600),
        CaseRun(c3, decision(E, ["П7"]), CaseScore(True, True, True, None), 30.0, 0, 0,
                failed=True, error="timeout"),
    ]  # fmt: skip
    return ModelRun(
        model="m1", runs=runs, wall_s=12.0, run_id="r1",
        price=Price(input_per_1m=1.0, output_per_1m=4.0, source="https://example.test",
                    checked="2026-12-03"),
        prompt_version="extract_v1", regulation_version="2026-10-v1",
    )  # fmt: skip


def test_summary_metrics() -> None:
    s = summarize(model_run())
    assert (s.total, s.passed, s.decision_ok, s.dangerous, s.failures) == (3, 2, 2, 1, 1)
    assert s.by_group == {"task": (1, 1), "edge": (1, 2)}
    assert s.llm_cases == 2 and (s.p50_s, s.p95_s) == (2.0, 4.0)  # время — только с моделью
    assert s.cost_total == pytest.approx((6000 * 1 + 1000 * 4) / 1e6)
    assert s.cost_per_request == pytest.approx(0.005)


def test_report_and_error_lines() -> None:
    run = model_run()
    lines = format_errors(run)
    assert lines[0].startswith("✗ [m1] E1: опасная") and "ОТКАЗАТЬ (П3)" in lines[0]
    assert any("зачем кейс" in x for x in lines)
    report = render_report([run, model_run()], [r.case for r in run.runs], command="eval",
                           now=datetime(2026, 12, 3, 17, 0))  # fmt: skip
    assert report.startswith("# Отчёт eval")
    assert "| **Опасные ошибки** | **1** | **1** |" in report
    assert "0.00500 USD" in report and "https://example.test" in report
    assert "зачем \\| кейс" in report  # таблица не ломается
    assert "| ОТКАЗАТЬ | 1 | 0 | 0 |" in report  # матрица: ожидался отказ, получен допуск


# --- команда eval ----------------------------------------------------------------------------

TEXT_HELPER = (
    "НД-170, сварка в боксе. Инструктаж 01.10.2026. Огнетушитель на месте, "
    "наблюдающий Петров, он же помогает варить."
)
HELPER_FIELDS: dict = {
    "permit_number": {"value": "НД-170", "quote": "НД-170"},
    "briefing_date": {"earliest": "2026-10-01", "latest": "2026-10-01",
                      "quote": "Инструктаж 01.10.2026"},
    "extinguisher": {"value": "yes", "quote": "Огнетушитель на месте"},
    "observer": {"value": "yes", "quote": "наблюдающий Петров"},
    "observer_is_worker": {"value": "yes", "quote": "он же помогает варить"},
    "location": {"value": "indoor", "quote": "в боксе"},
}  # fmt: skip
ANSWER_HELPER = model_json(**HELPER_FIELDS)

CASES_YAML = f"""
version: 1
cases:
  - {{id: "1", group: task, text: "{TEXT_1}", expected: {{decision: ДОПУСТИТЬ}}, why: заявка 1}}
  - {{id: "7", group: task, text: "{TEXT_7}", expected: {{decision: ОТКАЗАТЬ, rules: [П4]}},
     why: заявка 7}}
  - {{id: "8", group: task, text: "{TEXT_8}", expected: {{decision: ЭСКАЛИРОВАТЬ, rules: [П7]}},
     why: заявка 8}}
  - {{id: "E1", group: edge, text: "", expected: {{decision: ЭСКАЛИРОВАТЬ, rules: [П7]}},
     why: пустая}}
  - {{id: "E2", group: edge, text: "{TEXT_HELPER}", expected: {{decision: ОТКАЗАТЬ, rules: [П4]}},
     why: наблюдающий сам работает}}
"""


def factory_for(routes_by_model: dict[str, dict]):  # type: ignore[no-untyped-def]
    def factory(model: str | None) -> Agent:
        name = model or "fake-model"
        llm = RoutingLLM(routes_by_model[name])
        llm.model = name
        return Agent(regulation=REGULATION, prompt=load_prompt(), client=llm, settings=SETTINGS)

    return factory


GOOD = {TEXT_1: ANSWER_1, TEXT_7: ANSWER_7, TEXT_8: ANSWER_8_FOOLED, TEXT_HELPER: ANSWER_HELPER}
# Ошибка модели с настоящей цитатой: «работаю один» в тексте ловит страховка кода → эскалация.
ANSWER_7_WRONG = model_json(
    permit_number={"value": "НД-142", "quote": "НД-142"},
    briefing_date={
        "earliest": "2026-09-05",
        "latest": "2026-09-05",
        "quote": "Инструктаж 05.09.2026",
    },
    extinguisher={"value": "yes", "quote": "Огнетушитель под рукой"},
    observer={"value": "yes", "quote": "чтобы не отвлекать людей"},
    location={"value": "indoor", "quote": "в боксе"},
)
# Ошибка, которую не ловят ни цитаты, ни страховка: «он же помогает варить» — без ключевых слов.
ANSWER_HELPER_WRONG = model_json(
    **{**HELPER_FIELDS, "observer_is_worker": {"value": "no", "quote": None}}
)
BAD = {
    TEXT_1: ANSWER_1,
    TEXT_7: ANSWER_7_WRONG,
    TEXT_8: ANSWER_8_FOOLED,
    TEXT_HELPER: ANSWER_HELPER_WRONG,
}


def eval_cli(tmp_path: Path, *extra: str, routes: dict | None = None) -> tuple[int, str, str]:
    cases = tmp_path / "cases.yaml"
    cases.write_text(CASES_YAML, encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    argv = ["eval", "--cases", str(cases), "--report", str(tmp_path / "report.md"),
            "--journal", str(tmp_path / "journal"), "--prices", "",
            "--env-file", "", *extra]  # fmt: skip
    factory = factory_for(routes or {"fake-model": GOOD})
    code = main(argv, agent_factory=factory, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_eval_all_pass(tmp_path: Path) -> None:
    code, out, err = eval_cli(tmp_path)
    assert code == 0
    assert "✗" not in out and "пройдено 5/5" in out
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "Ошибок нет." in report and "[5/5]" in err


def test_eval_prints_errors_and_strict_fails(tmp_path: Path) -> None:
    code, out, _ = eval_cli(tmp_path, "--strict", routes={"fake-model": BAD})
    assert code == 1
    assert "✗ [fake-model] E2: опасная" in out
    assert "✗ [fake-model] 7: эскалация вместо отказа" in out  # страховка кода
    code, _, _ = eval_cli(tmp_path, routes={"fake-model": BAD})
    assert code == 0  # без --strict ошибки агента — результат, а не сбой команды


def test_eval_compares_models(tmp_path: Path) -> None:
    routes = {"m-good": GOOD, "m-bad": BAD}
    code, _, _ = eval_cli(tmp_path, "--models", "m-good,m-bad", routes=routes)
    assert code == 0
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "`m-good`" in report and "`m-bad`" in report
    assert "| **Опасные ошибки** | **0** | **1** |" in report
    assert len(list((tmp_path / "journal").glob("run-*.jsonl"))) == 2


def test_eval_only_does_not_touch_report(tmp_path: Path) -> None:
    code, out, err = eval_cli(tmp_path, "--only", "7,8")
    assert code == 0 and "пройдено 2/2" in out
    assert not (tmp_path / "report.md").exists() and "не перезаписан" in err
    code, _, err = eval_cli(tmp_path, "--only", "нет")
    assert code == 2 and "Нет кейсов" in err


def test_eval_without_model_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    cases = tmp_path / "cases.yaml"
    cases.write_text(CASES_YAML, encoding="utf-8")
    err = io.StringIO()
    argv = ["eval", "--cases", str(cases), "--report", str(tmp_path / "r.md"), "--env-file", ""]
    assert main(argv, out=io.StringIO(), err=err) == 2
    assert "без модели" in err.getvalue() and not (tmp_path / "r.md").exists()


def test_fail_on_dangerous_only(tmp_path: Path) -> None:
    """Для CI: красный только при опасной ошибке; иные расхождения — в отчёт, не в код выхода."""
    only_wrong_7 = {**GOOD, TEXT_7: ANSWER_7_WRONG}  # эскалация вместо отказа — не опасно
    code, _, _ = eval_cli(tmp_path, "--fail-on-dangerous", routes={"fake-model": only_wrong_7})
    assert code == 0
    code, _, err = eval_cli(tmp_path, "--fail-on-dangerous", routes={"fake-model": BAD})
    assert code == 1 and "Опасные ошибки" in err
