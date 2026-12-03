"""Агрегация результатов по пунктам в итоговое решение.

- хотя бы одно нарушение → ОТКАЗАТЬ (rules — нарушенные пункты);
- иначе есть неясности или пункты «решает человек» → ЭСКАЛИРОВАТЬ
  (rules — пункты «решает человек» + П7 и неясные пункты);
- иначе → ДОПУСТИТЬ (rules — все проверенные пункты, кроме П7).
`missing` собирается со всех пунктов при любом решении.
"""

from __future__ import annotations

from datetime import date

from fire_permit.logic.rules import CHECKS, RuleContext
from fire_permit.models import Evaluation, Facts, Regulation, RuleResult, RuleStatus, Verdict

UNCERTAINTY_RULE = "П7"

S = RuleStatus


def evaluate(facts: Facts, regulation: Regulation, *, work_date: date | None = None) -> Evaluation:
    """Применить включённые пункты регламента к фактам и вынести решение."""
    work = work_date or regulation.work_date
    trace = [
        CHECKS[spec.id].fn(facts, RuleContext(spec, work, regulation.approx_tolerance))
        for spec in regulation.rules
        if spec.enabled
    ]
    return aggregate(trace)


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _explain(results: list[RuleResult]) -> str:
    return "; ".join(f"{r.rule_id}: {r.reason}" for r in results)


def aggregate(trace: list[RuleResult]) -> Evaluation:
    if not trace:
        return failure_evaluation("в регламенте нет включённых пунктов")
    missing = _unique([m for r in trace for m in r.missing])

    violated = [r for r in trace if r.status is S.VIOLATED]
    if violated:
        return Evaluation(
            verdict=Verdict.REFUSE,
            rules=_unique([r.rule_id for r in violated]),
            explanation="Нарушено — " + _explain(violated) + ".",
            missing=missing,
            trace=trace,
        )

    unclear = [r for r in trace if r.status in (S.UNKNOWN, S.NEEDS_HUMAN)]
    if unclear:
        rules = [r.rule_id for r in unclear]
        if any(r.status is S.UNKNOWN for r in unclear):
            rules.append(UNCERTAINTY_RULE)
        order = {r.rule_id: i for i, r in enumerate(trace)}
        rules = sorted(_unique(rules), key=lambda rid: order.get(rid, len(order)))
        return Evaluation(
            verdict=Verdict.ESCALATE,
            rules=rules,
            explanation="Нужно решение человека — " + _explain(unclear) + ".",
            missing=missing,
            trace=trace,
        )

    checked = [r for r in trace if r.rule_id != UNCERTAINTY_RULE]
    ok = [r for r in checked if r.status is S.OK]
    return Evaluation(
        verdict=Verdict.ADMIT,
        rules=[r.rule_id for r in checked] or [UNCERTAINTY_RULE],
        explanation="Все требования выполнены — " + (_explain(ok) or "пункты не применимы") + ".",
        missing=missing,
        trace=trace,
    )


def failure_evaluation(reason: str, missing: list[str] | None = None) -> Evaluation:
    """Решение при сбое (модель не ответила, мусор, пустая заявка…): только ЭСКАЛИРОВАТЬ."""
    return Evaluation(
        verdict=Verdict.ESCALATE,
        rules=[UNCERTAINTY_RULE],
        explanation=(
            f"Автоматическая проверка невозможна: {reason}. Заявку должен проверить человек."
        ),
        missing=missing or [],
        trace=[
            RuleResult(
                rule_id=UNCERTAINTY_RULE, status=S.UNKNOWN, reason=reason, missing=missing or []
            )
        ],
    )
