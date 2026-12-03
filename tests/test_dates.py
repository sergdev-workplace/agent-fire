from datetime import date

import pytest

from fire_permit.logic.dates import (
    briefing_deadline,
    distinct_full_dates,
    format_date,
    parse_date_range,
)

WORK = date(2026, 10, 15)


@pytest.mark.parametrize(
    ("work", "months", "expected"),
    [
        (date(2026, 10, 15), 6, date(2026, 4, 15)),
        (date(2026, 8, 31), 6, date(2026, 2, 28)),  # конец месяца прижимается
        (date(2028, 8, 31), 6, date(2028, 2, 29)),  # високосный год
        (date(2026, 3, 10), 6, date(2025, 9, 10)),  # переход через год
    ],
)
def test_briefing_deadline(work: date, months: int, expected: date) -> None:
    assert briefing_deadline(work, months) == expected


def d(y: int, m: int, day: int) -> date:
    return date(y, m, day)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("инструктаж по ПБ 03.09.2026", (d(2026, 9, 3), d(2026, 9, 3))),
        ("инструктаж 3.9.26", (d(2026, 9, 3), d(2026, 9, 3))),
        ("03/09/2026", (d(2026, 9, 3), d(2026, 9, 3))),
        ("2026-09-03", (d(2026, 9, 3), d(2026, 9, 3))),
        ("инструктаж 03.09", (d(2026, 9, 3), d(2026, 9, 3))),
        ("инструктаж 20.11", (d(2025, 11, 20), d(2025, 11, 20))),  # без года, позже даты работ
        ("3 сентября 2026 г.", (d(2026, 9, 3), d(2026, 9, 3))),
        ("3 сентября", (d(2026, 9, 3), d(2026, 9, 3))),
        ("инструктаж 1 мая", (d(2026, 5, 1), d(2026, 5, 1))),
        ("в сентябре", (d(2026, 9, 1), d(2026, 9, 30))),
        ("в марте 2025 года", (d(2025, 3, 1), d(2025, 3, 31))),
        ("в декабре", (d(2025, 12, 1), d(2025, 12, 31))),
        ("Инструктаж проходил в начале весны.", (d(2026, 3, 1), d(2026, 3, 31))),
        ("весной", (d(2026, 3, 1), d(2026, 5, 31))),
        ("в конце лета", (d(2026, 8, 1), d(2026, 8, 31))),
        ("в середине зимы", (d(2026, 1, 1), d(2026, 1, 31))),
        ("зимой", (d(2025, 12, 1), d(2026, 2, 28))),
        ("в начале зимы", (d(2025, 12, 1), d(2025, 12, 31))),
        ("осенью", (d(2026, 9, 1), d(2026, 11, 30))),
    ],
)
def test_parse_date_range(text: str, expected: tuple[date, date]) -> None:
    assert parse_date_range(text, reference=WORK) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "инструктаж был",
        "31.02.2026",  # несуществующая дата
        "стаж 20 лет",  # «лет» — не сезон
        "маяк у склада",  # «ма» — не месяц
        "наряд НД-114",
    ],
)
def test_parse_date_range_returns_none(text: str) -> None:
    assert parse_date_range(text, reference=WORK) is None


def test_format_date() -> None:
    assert format_date(date(2026, 4, 5)) == "05.04.2026"


# --- все даты с годом -------------------------------------------------------------------


def _d(y: int, m: int, d: int) -> tuple[date, date]:
    return date(y, m, d), date(y, m, d)


@pytest.mark.parametrize(
    "text, expected",
    [
        (
            "Инструктаж 03.09.2026, хотя в журнале стоит 12.03.2026",
            [_d(2026, 9, 3), _d(2026, 3, 12)],
        ),
        ("инструктаж 03.09.2026 (3.9.26)", [_d(2026, 9, 3)]),
        ("2026-09-03 и 01/02/2026", [_d(2026, 9, 3), _d(2026, 2, 1)]),
        ("ветер 3.5 м/с, инструктаж 03.09.2026", [_d(2026, 9, 3)]),  # 3.5 — не дата
        ("инструктаж 31.02.2026", []),
        ("инструктаж летом", []),
    ],
)
def test_distinct_full_dates(text: str, expected: list[tuple[date, date]]) -> None:
    assert distinct_full_dates(text, reference=date(2026, 10, 15)) == expected
