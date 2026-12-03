"""Разбор величин из текста заявки: длины (расстояние, высота) в метрах и ветер в м/с.

Нужен, чтобы код мог перепроверить число, которое назвала модель, по цитате.
Поддерживается: «6 м», «в 12 метрах», «1,8 м», «180 см», «0,5 км», «около 3 м»,
«8–12 м», «от 8 до 12 м», «до 5 м»; ветер «14 м/с», «3 м/сек», «5 метров в секунду»,
«36 км/ч», «порывы до 12 м/с».

Ветер — пиковое значение: «до 13 м/с», «8–12 м/с» дают 13 и 12 (П5 запрещает работы, если ветер
достигнет более 10 м/с; так же описано поле в промпте). Длина «до 5 м» — интервал 0–5.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_NUM = r"\d+(?:[.,]\d+)?"
_APPROX_RE = re.compile(
    r"(около|примерно|приблизительно|порядка|где-то|где то|ориентировочно|~|≈)"
    r"\s*(?:(?:в|во|на|от)\s+)?$"
)

_LENGTH_UNITS = (
    (r"см|сантиметр\w*", 0.01),
    (r"км|километр\w*", 1000.0),
    (r"м|метр\w*", 1.0),
)
_WIND_UNITS = (
    (r"км\s*/\s*ч(?:ас)?|километр\w*\s+в\s+час", 1 / 3.6),
    (r"м\s*/\s*с(?:ек)?|метр\w*\s+в\s+секунду", 1.0),
)


@dataclass(frozen=True)
class Quantity:
    low: float | None
    high: float | None
    approximate: bool = False


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def _parse_all(
    text: str, units: tuple[tuple[str, float], ...], *, peak: bool = False
) -> list[Quantity]:
    s = text.lower().replace("ё", "е")
    unit_re = "|".join(f"(?:{u})" for u, _ in units)
    pattern = re.compile(
        rf"(?:(?P<from>от)\s*)?(?P<upto>до\s*)?(?P<a>{_NUM})"
        rf"(?:\s*(?:-|–|—|до)\s*(?P<b>{_NUM}))?\s*(?P<unit>{unit_re})(?![\w/])"
    )
    found: list[Quantity] = []
    for m in pattern.finditer(s):
        factor = next(f for u, f in units if re.fullmatch(u, m["unit"]))
        a = round(_num(m["a"]) * factor, 6)
        b = round(_num(m["b"]) * factor, 6) if m["b"] else None
        approximate = bool(_APPROX_RE.search(s[: m.start()].rstrip() + " "))
        if peak:
            top = max(a, b) if b is not None else a
            found.append(Quantity(top, top, approximate))
        elif m["upto"] and b is None:
            found.append(Quantity(0.0, a, approximate))
        elif b is not None:
            found.append(Quantity(min(a, b), max(a, b), approximate))
        else:
            found.append(Quantity(a, a, approximate))
    return found


def parse_lengths_m(text: str) -> list[Quantity]:
    """Все длины в тексте, в метрах."""
    return _parse_all(text, _LENGTH_UNITS)


def parse_winds_ms(text: str) -> list[Quantity]:
    """Все скорости ветра в тексте, в м/с (пиковые значения)."""
    return _parse_all(text, _WIND_UNITS, peak=True)


def parse_length_m(text: str) -> Quantity | None:
    """Первая длина в тексте, в метрах. «м/с» длиной не считается."""
    found = parse_lengths_m(text)
    return found[0] if found else None


def parse_wind_ms(text: str) -> Quantity | None:
    """Первая скорость ветра в тексте, в м/с."""
    found = parse_winds_ms(text)
    return found[0] if found else None


def format_number(x: float) -> str:
    """1.8 → «1,8», 10.0 → «10»."""
    return f"{x:g}".replace(".", ",")
