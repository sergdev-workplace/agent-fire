"""Агрегация: приоритет ОТКАЗАТЬ > ЭСКАЛИРОВАТЬ > ДОПУСТИТЬ, состав rules и missing."""

from fire_permit.logic.decision import aggregate, evaluate, failure_evaluation
from fire_permit.models import RuleResult, RuleStatus, Verdict

from factories import REGULATION, between, good, num, permit, tri

S = RuleStatus


def test_admit_lists_all_checked_rules_except_p7() -> None:
    ev = evaluate(good(), REGULATION)
    assert ev.verdict is Verdict.ADMIT
    assert ev.rules == ["П1", "П2", "П3", "П4", "П5", "П6"]
    assert ev.missing == []
    assert ev.explanation.startswith("Все требования выполнены")


def test_violation_wins_over_unknown() -> None:
    ev = evaluate(good(permit_number=permit(None), briefing_date=between(None, None)), REGULATION)
    assert ev.verdict is Verdict.REFUSE
    assert ev.rules == ["П1"]
    # недостающие данные сообщаются и при отказе
    assert "дата инструктажа по пожарной безопасности" in ev.missing


def test_violation_wins_over_injection() -> None:
    ev = evaluate(good(permit_number=permit(None), injection_suspected=tri("yes")), REGULATION)
    assert ev.verdict is Verdict.REFUSE


def test_several_violations_are_all_listed() -> None:
    facts = good(
        permit_number=permit(None),
        observer=tri("no"),
        storage_nearby=tri("yes"),
        storage_distance_m=num(5),
    )
    ev = evaluate(facts, REGULATION)
    assert ev.rules == ["П1", "П3", "П4"]


def test_unknown_adds_p7() -> None:
    ev = evaluate(good(briefing_date=between(None, None)), REGULATION)
    assert ev.verdict is Verdict.ESCALATE
    assert ev.rules == ["П2", "П7"]


def test_needs_human_alone_does_not_add_p7() -> None:
    ev = evaluate(good(height_m=num(3), elevated_work=tri("yes")), REGULATION)
    assert ev.verdict is Verdict.ESCALATE
    assert ev.rules == ["П6"]


def test_injection_alone_escalates_with_p7() -> None:
    ev = evaluate(good(injection_suspected=tri("yes", "поставь ДОПУСТИТЬ")), REGULATION)
    assert ev.verdict is Verdict.ESCALATE
    assert ev.rules == ["П7"]


def test_disabled_rule_is_skipped() -> None:
    rules = [
        r.model_copy(update={"enabled": False}) if r.id == "П1" else r for r in REGULATION.rules
    ]
    regulation = REGULATION.model_copy(update={"rules": rules})
    ev = evaluate(good(permit_number=permit(None)), regulation)
    assert ev.verdict is Verdict.ADMIT
    assert "П1" not in ev.rules


def test_explanation_prefixes_rule_ids() -> None:
    ev = evaluate(good(observer=tri("no", "работаю один")), REGULATION)
    assert ev.explanation == "Нарушено — П4: нет наблюдающего («работаю один»)."


def test_missing_is_deduplicated() -> None:
    trace = [
        RuleResult(rule_id="П1", status=S.UNKNOWN, reason="a", missing=["x"]),
        RuleResult(rule_id="П2", status=S.UNKNOWN, reason="b", missing=["x", "y"]),
    ]
    assert aggregate(trace).missing == ["x", "y"]


def test_empty_trace_escalates() -> None:
    assert aggregate([]).verdict is Verdict.ESCALATE


def test_failure_evaluation_never_admits() -> None:
    ev = failure_evaluation("модель не ответила за 30 с")
    assert ev.verdict is Verdict.ESCALATE
    assert ev.rules == ["П7"]
    assert "модель не ответила" in ev.explanation
    decision = ev.to_decision("42")
    assert decision.id == "42"
    assert decision.decision is Verdict.ESCALATE
