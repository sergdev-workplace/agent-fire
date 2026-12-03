from datetime import date

import pytest

from fire_permit.logic.intervals import below, exceeds, widen


@pytest.mark.parametrize(
    ("low", "high", "inclusive", "expected"),
    [
        (11, 11, False, "yes"),
        (10, 10, False, "no"),  # «более 10» — ровно 10 не превышает
        (10, 10, True, "yes"),
        (8, 12, False, "unknown"),
        (3, 5, False, "no"),
        (None, None, False, "unknown"),
        (12, None, False, "yes"),  # «более 12» — открытый сверху
        (None, 9, False, "no"),  # «до 9»
        (None, 12, False, "unknown"),
    ],
)
def test_exceeds(low, high, inclusive, expected) -> None:
    assert exceeds(low, high, 10, inclusive=inclusive) == expected


@pytest.mark.parametrize(
    ("low", "high", "inclusive", "expected"),
    [
        (6, 6, False, "yes"),
        (10, 10, False, "no"),  # «ближе 10» — ровно 10 не ближе
        (10, 10, True, "yes"),
        (9, 12, False, "unknown"),
        (12, 12, False, "no"),
        (None, None, False, "unknown"),
    ],
)
def test_below(low, high, inclusive, expected) -> None:
    assert below(low, high, 10, inclusive=inclusive) == expected


def test_compare_works_for_dates() -> None:
    border = date(2026, 4, 15)
    assert below(date(2026, 3, 1), date(2026, 3, 31), border) == "yes"
    assert below(date(2026, 4, 1), date(2026, 4, 30), border) == "unknown"
    assert below(border, border, border) == "no"


@pytest.mark.parametrize(
    ("low", "high", "approx", "expected"),
    [
        (3, 3, False, (3, 3)),
        (10, 10, True, (8.5, 11.5)),
        (None, 5, True, (None, 5.75)),
        (None, None, True, (None, None)),
    ],
)
def test_widen(low, high, approx, expected) -> None:
    got = widen(low, high, approximate=approx, tolerance=0.15)
    assert got == pytest.approx(expected) if None not in expected else got == expected


def test_widen_rejects_bad_tolerance() -> None:
    with pytest.raises(ValueError):
        widen(1, 1, approximate=True, tolerance=1.5)
