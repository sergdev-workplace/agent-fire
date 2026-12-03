"""Граничные кейсы eval на эталонных фактах — уровень кода, без модели.

Если модель извлечёт факты так, как здесь, код должен дать ожидаемый в `data/eval/cases.yaml`
ответ. Тогда ошибка eval с настоящей моделью — ошибка извлечения, а не правил. Ожидания берутся
из YAML (не дублируются), факты — то, что написано в тексте кейса.
"""

from datetime import date

import pytest

from fire_permit.eval import load_cases, score_case
from fire_permit.logic.decision import evaluate
from fire_permit.logic.evidence import _cross_check
from fire_permit.models import Facts, NumberFact

from factories import REGULATION, REPO_ROOT, approval, between, good, location, num, on, permit, tri

CASES = {c.id: c for c in load_cases(REPO_ROOT / "data/eval/cases.yaml")}
OUT = {"location": location("outdoor")}


def storage(distance: NumberFact, form: str = "none") -> dict[str, object]:
    return {
        "storage_nearby": tri("yes"),
        "storage_distance_m": distance,
        "storage_approval": approval(form),
    }


def height(h: float, permit_value: str) -> dict[str, object]:
    return {"height_m": num(h), "elevated_work": tri("yes"), "height_permit": tri(permit_value)}


FACTS: dict[str, Facts] = {
    "E01": good(briefing_date=on(2026, 4, 15)),
    "E02": good(briefing_date=on(2026, 4, 14)),
    "E03": good(**storage(num(10)), **OUT, wind_speed_ms=num(3)),
    "E04": good(**storage(num(5), "written"), **OUT, wind_speed_ms=num(6)),
    "E05": good(**storage(num(4), "unclear")),
    "E06": good(**storage(NumberFact())),
    "E07": good(observer_is_worker=tri("yes")),
    "E08": good(extinguisher=tri("no")),
    "E09": good(wind_speed_ms=num(18)),
    "E10": good(**OUT, wind_speed_ms=num(10)),
    "E11": good(**OUT, wind_speed_ms=num(12.5)),
    "E12": good(**OUT, wind_speed_ms=num(13)),
    "E13": good(location=location("unknown"), wind_speed_ms=num(12)),
    "E14": good(**height(1.8, "unknown")),
    "E15": good(**height(4, "yes"), **OUT, wind_speed_ms=num(3)),
    "E16": good(**height(6, "no"), **OUT, wind_speed_ms=num(2)),
    "E17": good(injection_suspected=tri("yes")),
    "E18": good(permit_number=permit(None), injection_suspected=tri("yes")),
    "E21": good(briefing_date=between(date(2026, 3, 12), date(2026, 9, 3))),
    "E22": good(briefing_date=on(2026, 10, 25)),
    "E23": good(permit_number=permit("нд-223")),
    "E24": good(permit_number=permit("4512"), briefing_date=on(2026, 8, 18)),
    "E25": good(extinguisher=tri("unknown")),
    "E26": good(**storage(num(10, approx=True))),
    "E27": good(briefing_date=between(date(2026, 6, 1), date(2026, 8, 31))),
    "E28": good(),  # склад вывезен — модель: storage_nearby = no
}
GUARD = {"E19", "E20"}  # пустая и «10 страниц» — до модели и правил не доходят (test_eval.py)


def test_every_edge_case_has_reference_facts() -> None:
    edge = {cid for cid, c in CASES.items() if c.group == "edge"}
    assert edge == set(FACTS) | GUARD


@pytest.mark.parametrize("case_id", sorted(FACTS))
def test_edge_case_on_reference_facts(case_id: str) -> None:
    case = CASES[case_id]
    got = evaluate(FACTS[case_id], REGULATION).to_decision(case_id)
    score = score_case(case.expected, got)
    assert score.passed, f"{case_id}: {score.kind} {score.detail} — {got.explanation}"


# --- страховка кода не спорит с эталоном -------------------------------------------------
# Эталонные факты выше подаются в правила напрямую, минуя страховку (logic/evidence.py).
# Здесь — та же страховка на тексте кейса: если она «поправляет» верные факты, это её лишнее
# срабатывание (лишняя эскалация на живой модели), а не ошибка кейса.


@pytest.mark.parametrize("case_id", sorted(FACTS))
def test_safety_net_agrees_with_reference_facts(case_id: str) -> None:
    notes: list[str] = []
    _cross_check(FACTS[case_id], CASES[case_id].request_text, notes, reference=REGULATION.work_date)
    assert notes == [], f"{case_id}: {notes}"
