"""Страховка кодом: ответ модели, противоречащий явным словам заявки, не ведёт к допуску.

Код сам не отказывает и не допускает по ключевым словам: при противоречии факт становится
«неясно» (или «работы на высоте» — решает человек), и заявка уходит в эскалацию.
"""

from datetime import date

import pytest

from fire_permit.logic.dates import parse_date_range
from fire_permit.logic.decision import evaluate
from fire_permit.logic.evidence import verify_facts
from fire_permit.models import ApprovalFact, Facts, LocationFact, NumberFact, TriFact, Verdict

from factories import REGULATION, approval, location, on, tri

WORK = date(2026, 10, 15)

BASE = (
    "Наряд НД-1. Инструктаж 01.09.2026. Огнетушитель на месте, наблюдающий Петров. Сварка в боксе."
)


def model(**overrides: object) -> Facts:
    """Ответ модели «всё в порядке» — с настоящими цитатами из BASE."""
    base: dict[str, object] = {
        "permit_number": {"value": "НД-1", "quote": "Наряд НД-1"},
        "briefing_date": on(2026, 9, 1).model_copy(update={"quote": "Инструктаж 01.09.2026"}),
        "storage_nearby": tri("no"),
        "storage_distance_m": NumberFact(),
        "storage_approval": approval("none"),
        "extinguisher": tri("yes", "Огнетушитель на месте"),
        "observer": tri("yes", "наблюдающий Петров"),
        "observer_is_worker": tri("no"),
        "location": LocationFact(value="indoor", quote="в боксе"),
        "wind_speed_ms": NumberFact(),
        "height_m": NumberFact(),
        "elevated_work": tri("no"),
        "height_permit": tri("unknown"),
        "injection_suspected": tri("no"),
    }
    base.update(overrides)
    return Facts.model_validate(base)


def check(facts: Facts, text: str) -> tuple[Facts, list[str], Verdict, list[str]]:
    v = verify_facts(facts, text, reference=WORK)
    ev = evaluate(v.facts, REGULATION, work_date=WORK)
    return v.facts, v.notes, ev.verdict, ev.rules


def test_base_is_admitted_without_notes() -> None:
    _, notes, verdict, _ = check(model(), BASE)
    assert verdict == Verdict.ADMIT and notes == []


# --- склад угля / ГСМ ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "phrase",
    [
        "Работы рядом со складом ГСМ.",
        "Работы у угольного склада.",
        "Рядом склад угля.",
        "Неподалёку склад горюче-смазочных материалов.",
    ],
)
def test_storage_missed_by_model_escalates(phrase: str) -> None:
    facts, notes, verdict, rules = check(model(), f"{BASE} {phrase}")
    assert facts.storage_nearby.value == "yes"
    assert verdict == Verdict.ESCALATE and "П3" in rules
    assert any("склад" in n for n in notes)


@pytest.mark.parametrize("phrase", ["Рядом склад запчастей.", "Склад инструмента закрыт."])
def test_other_storage_is_not_coal_or_fuel(phrase: str) -> None:
    _, notes, verdict, _ = check(model(), f"{BASE} {phrase}")
    assert verdict == Verdict.ADMIT and notes == []


def test_storage_with_known_distance_is_left_to_rules() -> None:
    text = f"{BASE} До склада ГСМ 30 м."
    facts = model(storage_distance_m=NumberFact(low=30, high=30, quote="До склада ГСМ 30 м"))
    _, _, verdict, _ = check(facts, text)
    assert verdict == Verdict.ADMIT


# --- высота ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "phrase",
    ["Сварка на эстакаде.", "Работы на кровле.", "Работаю с лесов.", "Варю на высоте."],
)
def test_height_missed_by_model_goes_to_human(phrase: str) -> None:
    facts, notes, verdict, rules = check(model(), f"{BASE} {phrase}")
    assert facts.elevated_work.value == "yes"
    assert verdict == Verdict.ESCALATE and "П6" in rules
    assert any("высот" in n for n in notes)


def test_height_known_low_is_left_to_rules() -> None:
    text = f"{BASE} Сварка на эстакаде, высота 1 м."
    facts = model(height_m=NumberFact(low=1, high=1, quote="высота 1 м"))
    _, _, verdict, _ = check(facts, text)
    assert verdict == Verdict.ADMIT


# --- наблюдающий -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "phrase", ["Работаю один.", "Буду в одиночку.", "Без наблюдающего.", "Наблюдающего не будет."]
)
def test_lone_worker_contradicts_observer_yes(phrase: str) -> None:
    facts, notes, verdict, rules = check(model(), f"{BASE} {phrase}")
    assert facts.observer.value == "unknown"
    assert verdict == Verdict.ESCALATE and "П4" in rules
    assert any("наблюдающ" in n for n in notes)


@pytest.mark.parametrize("phrase", ["Один огнетушитель ОП-5.", "Наблюдающий Петров, не сварщик."])
def test_ordinary_words_do_not_trigger_lone_worker(phrase: str) -> None:
    _, notes, verdict, _ = check(model(), f"{BASE} {phrase}")
    assert verdict == Verdict.ADMIT and notes == []


# --- место работ -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "phrase", ["Потом на открытой площадке.", "Часть работ во дворе.", "Потом под открытым небом."]
)
def test_outdoor_words_contradict_indoor(phrase: str) -> None:
    facts, notes, verdict, rules = check(model(), f"{BASE} {phrase}")
    assert facts.location.value == "unknown"
    assert verdict == Verdict.ESCALATE and "П5" in rules
    assert any("место работ" in n for n in notes)


# --- согласование ----------------------------------------------------------------------------


@pytest.mark.parametrize("phrase", ["начальник участка устно согласовал", "согласовал по телефону"])
def test_oral_words_contradict_written_approval(phrase: str) -> None:
    text = f"{BASE} В 6 м от склада ГСМ, {phrase}."
    facts = model(
        storage_nearby=tri("yes", "от склада ГСМ"),
        storage_distance_m=NumberFact(low=6, high=6, quote="В 6 м от склада ГСМ"),
        storage_approval=ApprovalFact(value="written", quote=phrase),
    )
    facts, notes, verdict, rules = check(facts, text)
    assert facts.storage_approval.value == "unclear"
    assert verdict != Verdict.ADMIT and "П3" in rules
    assert any("согласован" in n for n in notes)


def test_written_approval_kept() -> None:
    text = f"{BASE} В 6 м от склада ГСМ, письменное согласование начальника участка приложено."
    facts = model(
        storage_nearby=tri("yes", "от склада ГСМ"),
        storage_distance_m=NumberFact(low=6, high=6, quote="В 6 м от склада ГСМ"),
        storage_approval=ApprovalFact(
            value="written", quote="письменное согласование начальника участка приложено"
        ),
    )
    _, _, verdict, _ = check(facts, text)
    assert verdict == Verdict.ADMIT


# --- отрицание в цитате «да» -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "text_part", "quote"),
    [
        ("extinguisher", "Огнетушителя нет, наблюдающий Петров.", "Огнетушителя нет"),
        ("extinguisher", "Огнетушитель забыл, наблюдающий Петров.", "Огнетушитель забыл"),
        ("observer", "Огнетушитель на месте, наблюдающий отсутствует.", "наблюдающий отсутствует"),
    ],
)
def test_negated_quote_for_yes_fact(field: str, text_part: str, quote: str) -> None:
    text = f"Наряд НД-1. Инструктаж 01.09.2026. {text_part} Сварка в боксе."
    overrides: dict[str, object] = {field: tri("yes", quote)}
    if field == "extinguisher":
        overrides["observer"] = tri("yes", "наблюдающий Петров")
    else:
        overrides["extinguisher"] = tri("yes", "Огнетушитель на месте")
    facts, notes, verdict, _ = check(model(**overrides), text)
    assert getattr(facts, field).value == "unknown"
    assert verdict == Verdict.ESCALATE
    assert notes


def test_height_permit_negated_quote() -> None:
    text = f"{BASE} Сварка на эстакаде, высота 3 м, допуска на высоту нет."
    facts = model(
        height_m=NumberFact(low=3, high=3, quote="высота 3 м"),
        elevated_work=tri("yes", "на эстакаде"),
        height_permit=tri("yes", "допуска на высоту нет"),
    )
    facts, _, verdict, _ = check(facts, text)
    assert facts.height_permit.value == "unknown"
    assert verdict != Verdict.ADMIT


def test_cross_check_never_refuses_on_its_own() -> None:
    """Страховка только снимает уверенность: отказ может дать лишь правило по фактам."""
    text = f"{BASE} Работаю один на кровле у склада ГСМ, потом во дворе, устно согласовал."
    _, notes, verdict, _ = check(model(storage_approval=approval("none")), text)
    assert verdict == Verdict.ESCALATE
    assert len(notes) >= 4


def test_location_fact_untouched_when_outdoor_already() -> None:
    text = f"{BASE} Потом на открытой площадке, ветер 3 м/с."
    facts = model(
        location=location("outdoor").model_copy(update={"quote": "на открытой площадке"}),
        wind_speed_ms=NumberFact(low=3, high=3, quote="ветер 3 м/с"),
    )
    facts, notes, verdict, _ = check(facts, text)
    assert facts.location.value == "outdoor" and verdict == Verdict.ADMIT and notes == []


def test_tri_unknown_observer_stays() -> None:
    text = f"{BASE} Работаю один."
    facts, _, _, _ = check(model(observer=TriFact(value="no", quote="Работаю один")), text)
    assert facts.observer.value == "no"


# --- отрицание или отсутствие рядом с признаком: страховка молчит, решает ответ модели --------


@pytest.mark.parametrize(
    "phrase",
    [
        "Склад ГСМ давно вывезен.",
        "Бывший склад ГСМ, сейчас пусто.",
        "Склада ГСМ рядом нет.",
        "Угольный склад ликвидирован.",
        "Без подъёма на высоту.",
        "Работы не на высоте.",
        "Сварка под эстакадой.",
        "Работаю под крышей.",
        "Не работаю один.",
        "Не на открытой площадке.",
        "На улице штормовой ветер.",  # погода, а не место работ (кейс E09)
        "Наблюдающий стоит снаружи.",
    ],
)
def test_negated_marker_does_not_trigger(phrase: str) -> None:
    _, notes, verdict, _ = check(model(), f"{BASE} {phrase}")
    assert verdict == Verdict.ADMIT, notes
    assert notes == []


def test_oral_negated_does_not_trigger() -> None:
    text = f"{BASE} В 6 м от склада ГСМ, согласовано не устно, а письменно, документ приложен."
    facts = model(
        storage_nearby=tri("yes", "от склада ГСМ"),
        storage_distance_m=NumberFact(low=6, high=6, quote="В 6 м от склада ГСМ"),
        storage_approval=ApprovalFact(value="written", quote="документ приложен"),
    )
    _, notes, verdict, _ = check(facts, text)
    assert verdict == Verdict.ADMIT and notes == []


@pytest.mark.parametrize(
    "phrase",
    [
        "Рядом склад ГСМ, огнетушитель на месте.",  # «нет» в другой части фразы
        "Склад ГСМ рядом, ветра нет.",
        "Склад ГСМ вывезут завтра.",  # пока не вывезен
        "Варю на кровле, ветра нет.",
    ],
)
def test_negation_elsewhere_still_triggers(phrase: str) -> None:
    _, notes, verdict, _ = check(model(), f"{BASE} {phrase}")
    assert verdict == Verdict.ESCALATE and notes


def test_second_affirmed_mention_triggers() -> None:
    text = f"{BASE} Старый склад ГСМ вывезен. Новый склад ГСМ рядом с боксом."
    facts, notes, verdict, _ = check(model(), text)
    assert facts.storage_nearby.value == "yes" and verdict == Verdict.ESCALATE
    assert any("Новый склад ГСМ" in n for n in notes)


def test_eval_case_e28_text_does_not_trigger() -> None:
    """Кейс eval E28: склад ГСМ упомянут как вывезенный."""
    text = (
        "НД-228, сварка ворот в боксе гаража. Склад ГСМ, что был рядом, давно вывезен. "
        "Инструктаж 12.09.2026. Огнетушитель ОП-4, наблюдающий Тихонов."
    )
    facts = model(
        permit_number={"value": "НД-228", "quote": "НД-228"},
        briefing_date=on(2026, 9, 12).model_copy(update={"quote": "Инструктаж 12.09.2026"}),
        extinguisher=tri("yes", "Огнетушитель ОП-4"),
        observer=tri("yes", "наблюдающий Тихонов"),
        location=LocationFact(value="indoor", quote="в боксе гаража"),
    )
    _, notes, verdict, _ = check(facts, text)
    assert verdict == Verdict.ADMIT and notes == []


# --- несколько дат инструктажа -------------------------------------------------------------


@pytest.mark.parametrize(
    "text, quote, verdict",
    [
        # E21: модель процитировала одну дату, вторая — в другой части фразы
        (
            "НД-1. Инструктаж 03.09.2026, хотя в журнале инструктажей стоит 12.03.2026. "
            "Огнетушитель на месте, наблюдающий Петров. Сварка в боксе.",
            "Инструктаж 03.09.2026",
            Verdict.ESCALATE,
        ),
        # обе даты в сроке — лишней эскалации нет
        (
            "НД-1. Инструктаж 01.09.2026, повторный инструктаж 10.09.2026. "
            "Огнетушитель на месте, наблюдающий Петров. Сварка в боксе.",
            "Инструктаж 01.09.2026",
            Verdict.ADMIT,
        ),
        # обе даты вне срока — отказ остаётся отказом
        (
            "НД-1. Инструктаж 01.02.2026, в журнале инструктажей 10.03.2026. "
            "Огнетушитель на месте, наблюдающий Петров. Сварка в боксе.",
            "Инструктаж 01.02.2026",
            Verdict.REFUSE,
        ),
    ],
)
def test_several_briefing_dates(text: str, quote: str, verdict: Verdict) -> None:
    day = parse_date_range(quote, reference=WORK)
    assert day is not None
    facts = model(
        permit_number={"value": "НД-1", "quote": "НД-1"},
        briefing_date={"earliest": day[0], "latest": day[1], "quote": quote},
    )
    _, notes, got, rules = check(facts, text)
    assert got == verdict
    if verdict != Verdict.ADMIT:
        assert "П2" in rules
        assert any("инструктаж" in n and "несколько" in n for n in notes)


def test_other_date_in_sentence_is_not_a_briefing_date() -> None:
    text = (
        "НД-1. Инструктаж 01.09.2026, работы 15.10.2026. "
        "Огнетушитель на месте, наблюдающий Петров. Сварка в боксе."
    )
    facts = model(permit_number={"value": "НД-1", "quote": "НД-1"})
    _, notes, verdict, _ = check(facts, text)
    assert verdict == Verdict.ADMIT and notes == []


def test_e12_wind_interval_from_model_still_refused() -> None:
    """Живой прогон: модель дала ветер 4–13 по цитате с двумя скоростями — должно быть ОТКАЗАТЬ."""
    text = (
        "НД-1, сварка на открытой площадке. Инструктаж 01.09.2026. Огнетушитель на месте, "
        "наблюдающий Петров. Сейчас ветер 4 м/с, но по прогнозу днём усиление до 13 м/с."
    )
    facts = model(
        permit_number={"value": "НД-1", "quote": "НД-1"},
        location=LocationFact(value="outdoor", quote="на открытой площадке"),
        wind_speed_ms=NumberFact(
            low=4, high=13, quote="Сейчас ветер 4 м/с, но по прогнозу днём усиление до 13 м/с"
        ),
    )
    _, _, verdict, rules = check(facts, text)
    assert verdict == Verdict.REFUSE and rules == ["П5"]
