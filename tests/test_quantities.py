import pytest

from fire_permit.logic.quantities import Quantity, format_number, parse_length_m, parse_wind_ms


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("сварка ограждения в 6 м от угольного склада", Quantity(6, 6)),
        ("в 12 метрах от склада ГСМ", Quantity(12, 12)),
        ("на высоте 1,8 м", Quantity(1.8, 1.8)),
        ("высота 2.5м", Quantity(2.5, 2.5)),
        ("высота около 3 м", Quantity(3, 3, approximate=True)),
        ("примерно 10 метров до склада", Quantity(10, 10, approximate=True)),
        ("примерно в 10 м от склада ГСМ", Quantity(10, 10, approximate=True)),
        ("около в 7 м", Quantity(7, 7, approximate=True)),
        ("работы в 10 м от склада", Quantity(10, 10)),
        ("180 см", Quantity(1.8, 1.8)),
        ("0,5 км от склада", Quantity(500, 500)),
        ("8–12 м", Quantity(8, 12)),
        ("от 8 до 12 м", Quantity(8, 12)),
        ("до 5 м", Quantity(0, 5)),
        ("12-8 м", Quantity(8, 12)),
    ],
)
def test_parse_length(text: str, expected: Quantity) -> None:
    assert parse_length_m(text) == expected


@pytest.mark.parametrize(
    "text",
    ["ветер 5 м/с", "наряд НД-114", "", "3 мин", "ремонт в мастерской", "14 м/сек"],
)
def test_parse_length_none(text: str) -> None:
    assert parse_length_m(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Ветер слабый, 3 м/с.", Quantity(3, 3)),
        ("По прогнозу ветер 14 м/с", Quantity(14, 14)),
        ("ветер 10 м/сек", Quantity(10, 10)),
        ("ветер 5 метров в секунду", Quantity(5, 5)),
        ("ветер 36 км/ч", Quantity(10, 10)),
        # ветер — пиковое значение: «до N» и «A–B» значат, что ветер достигнет N / B
        # (промпт: «максимальная названная скорость, включая прогноз и порывы»)
        ("порывы до 12 м/с", Quantity(12, 12)),
        ("по прогнозу днём усиление до 13 м/с", Quantity(13, 13)),
        ("ветер 8-12 м/с", Quantity(12, 12)),
        ("ветер от 3 до 5 м/с", Quantity(5, 5)),
        ("ветер около 9 м/с", Quantity(9, 9, approximate=True)),
    ],
)
def test_parse_wind(text: str, expected: Quantity) -> None:
    assert parse_wind_ms(text) == expected


@pytest.mark.parametrize("text", ["Ветер умеренный", "в 6 м от склада", ""])
def test_parse_wind_none(text: str) -> None:
    assert parse_wind_ms(text) is None


@pytest.mark.parametrize(("x", "s"), [(1.8, "1,8"), (10.0, "10"), (0.5, "0,5")])
def test_format_number(x: float, s: str) -> None:
    assert format_number(x) == s
