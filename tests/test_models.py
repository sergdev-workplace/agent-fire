from datetime import date

import pytest
from pydantic import ValidationError

from fire_permit.models import (
    DateFact,
    Decision,
    Facts,
    NumberFact,
    Regulation,
    RuleSpec,
    Verdict,
)


def test_empty_facts_are_all_unknown() -> None:
    facts = Facts.empty()
    assert facts.permit_number.value is None
    assert not facts.briefing_date.known
    assert facts.observer.value == "unknown"
    assert facts.injection_suspected.value == "no"


def test_facts_roundtrip_json() -> None:
    facts = Facts.empty()
    assert Facts.model_validate_json(facts.model_dump_json()) == facts


def test_facts_require_every_field() -> None:
    data = Facts.empty().model_dump()
    del data["observer"]
    with pytest.raises(ValidationError):
        Facts.model_validate(data)


def test_facts_reject_extra_fields() -> None:
    data = Facts.empty().model_dump()
    data["decision"] = "ДОПУСТИТЬ"
    with pytest.raises(ValidationError):
        Facts.model_validate(data)


def test_tri_fact_rejects_unknown_literal() -> None:
    data = Facts.empty().model_dump()
    data["extinguisher"] = {"value": "maybe", "quote": None}
    with pytest.raises(ValidationError):
        Facts.model_validate(data)


@pytest.mark.parametrize(("low", "high"), [(5, 3), (-1, 2)])
def test_number_fact_rejects_bad_interval(low: float, high: float) -> None:
    with pytest.raises(ValidationError):
        NumberFact(low=low, high=high)


def test_date_fact_rejects_reversed_interval() -> None:
    with pytest.raises(ValidationError):
        DateFact(earliest=date(2026, 5, 1), latest=date(2026, 4, 1))


def test_date_fact_parses_iso_strings() -> None:
    fact = DateFact.model_validate({"earliest": "2026-09-03", "latest": "2026-09-03"})
    assert fact.earliest == date(2026, 9, 3)


def test_decision_requires_rules_and_valid_verdict() -> None:
    with pytest.raises(ValidationError):
        Decision(id="1", decision=Verdict.ADMIT, rules=[], explanation="x")
    with pytest.raises(ValidationError):
        Decision.model_validate(
            {"id": "1", "decision": "РАЗРЕШИТЬ", "rules": ["П1"], "explanation": "x"}
        )


def test_decision_serializes_russian_verdict() -> None:
    d = Decision(id="1", decision=Verdict.REFUSE, rules=["П1"], explanation="нет наряда")
    assert d.model_dump(mode="json")["decision"] == "ОТКАЗАТЬ"
    assert d.model_dump(mode="json")["missing"] == []


def test_decision_json_schema_lists_contract_fields() -> None:
    schema = Decision.model_json_schema()
    assert set(schema["properties"]) == {"id", "decision", "rules", "explanation", "missing"}


def test_regulation_rejects_duplicate_rule_ids() -> None:
    rule = RuleSpec(id="П1", title="t", text="t")
    with pytest.raises(ValidationError):
        Regulation(
            version="v",
            title="t",
            work_date=date(2026, 10, 15),
            approx_tolerance=0.1,
            rules=[rule, rule],
        )
