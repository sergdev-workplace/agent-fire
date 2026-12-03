"""Даты: граница давности инструктажа (П2) и разбор дат из текста заявки.

Разбор нужен, чтобы код мог перепроверить дату, которую назвала модель, по цитате.
Поддерживаются: 03.09.2026, 3.9.26, 03/09/2026, 2026-09-03, 03.09 (год — ближайший не позже
даты работ), «3 сентября [2026]», «в сентябре [2026]», «весной», «в начале весны»,
«в середине лета», «в конце зимы».
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from datetime import date

from dateutil.relativedelta import relativedelta

DateRange = tuple[date, date]

_MONTH_STEMS = (
    ("январ", 1), ("феврал", 2), ("мар", 3), ("апрел", 4), ("ма", 5), ("июн", 6),
    ("июл", 7), ("август", 8), ("сентябр", 9), ("октябр", 10), ("ноябр", 11), ("декабр", 12),
)  # fmt: skip

_MONTH_RE = (
    r"\b(январ[ьяе]|феврал[ьяе]|марта?|марте|апрел[ьяе]|ма[йяе]|июн[ьяе]|июл[ьяе]|"
    r"августа?|августе|сентябр[ьяе]|октябр[ьяе]|ноябр[ьяе]|декабр[ьяе])\b"
)
_YEAR_RE = r"(?:\s+(\d{4})(?:\s*(?:г\b\.?|года?\b))?)?"

_SEASON_WORDS = {
    "зима": 12, "зимы": 12, "зиме": 12, "зимой": 12, "зиму": 12,
    "весна": 3, "весны": 3, "весне": 3, "весной": 3, "весну": 3,
    "лето": 6, "лета": 6, "летом": 6,
    "осень": 9, "осени": 9, "осенью": 9,
}  # fmt: skip
_SEASON_RE = r"(?:\b(начал\w*|конц\w*|конец|середин\w*)\s+)?\b(" + "|".join(_SEASON_WORDS) + r")\b"


def briefing_deadline(work_date: date, max_age_months: int) -> date:
    """Самая ранняя допустимая дата инструктажа: дата работ минус N календарных месяцев."""
    return work_date - relativedelta(months=max_age_months)


def format_date(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def month_number(word: str) -> int:
    w = word.lower()
    for stem, num in _MONTH_STEMS:
        if w.startswith(stem):
            return num
    raise ValueError(f"не месяц: {word!r}")


def _month_range(year: int, month: int) -> DateRange:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _day(year: int, month: int, day: int) -> DateRange:
    d = date(year, month, day)  # ValueError на несуществующей дате
    return d, d


def _latest_not_after(reference: date, build: Callable[[int], DateRange]) -> DateRange | None:
    """Интервал без явного года: последний вариант, начавшийся не позже reference."""
    for year in range(reference.year + 1, reference.year - 4, -1):
        try:
            rng = build(year)
        except ValueError:  # например, 29.02 в невисокосный год
            continue
        if rng[0] <= reference:
            return rng
    return None


def _season_builder(first_month: int, part: str | None) -> Callable[[int], DateRange]:
    """Сезон целиком или его часть (начало/середина/конец = 1-й/2-й/3-й месяц).

    year — год, на который приходится конец сезона (зима 2026 = дек 2025 – фев 2026).
    """
    months = [(first_month + i - 1) % 12 + 1 for i in range(3)]
    prefix = (part or "")[:3]
    index = {"нач": 0, "сер": 1, "кон": 2}.get(prefix)
    chosen = months if index is None else [months[index]]

    def build(year: int) -> DateRange:
        def year_of(month: int) -> int:
            return year - 1 if first_month == 12 and month == 12 else year

        start = _month_range(year_of(chosen[0]), chosen[0])[0]
        end = _month_range(year_of(chosen[-1]), chosen[-1])[1]
        return start, end

    return build


def parse_date_range(text: str, *, reference: date) -> DateRange | None:
    """Найти в тексте первую дату и вернуть её как интервал [earliest, latest].

    reference — дата работ: даты без года относятся к ближайшему моменту не позже неё.
    Несуществующая дата (31.02.2026) → None.
    """
    s = text.lower().replace("ё", "е")
    try:
        if m := re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", s):
            return _day(int(m[1]), int(m[2]), int(m[3]))
        if m := re.search(r"\b(\d{1,2})[./](\d{1,2})[./](\d{4}|\d{2})\b", s):
            year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
            return _day(year, int(m[2]), int(m[1]))
    except ValueError:
        return None

    if m := re.search(r"\b(\d{1,2})\.(\d{1,2})\b(?![./]\d)", s):
        day, month = int(m[1]), int(m[2])
        return _latest_not_after(reference, lambda y: _day(y, month, day))

    if m := re.search(rf"\b(\d{{1,2}})\s+{_MONTH_RE}{_YEAR_RE}", s):
        day, month = int(m[1]), month_number(m[2])
        if m[3]:
            try:
                return _day(int(m[3]), month, day)
            except ValueError:
                return None
        return _latest_not_after(reference, lambda y: _day(y, month, day))

    if m := re.search(rf"{_MONTH_RE}{_YEAR_RE}", s):
        month = month_number(m[1])
        if m[2]:
            return _month_range(int(m[2]), month)
        return _latest_not_after(reference, lambda y: _month_range(y, month))

    if m := re.search(_SEASON_RE, s):
        return _latest_not_after(reference, _season_builder(_SEASON_WORDS[m[2]], m[1]))

    return None


# Только даты с годом: «3.5» в «ветер 3.5 м/с» — не дата.
_FULL_DATE_RE = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}[./]\d{1,2}[./](?:\d{4}|\d{2})\b")


def distinct_full_dates(text: str, *, reference: date) -> list[DateRange]:
    """Все разные даты с годом (дд.мм.гггг, дд/мм/гг, гггг-мм-дд) по порядку появления.

    Несуществующие даты пропускаются. Нужна, чтобы заметить противоречие («инструктаж 03.09.2026,
    хотя в журнале 12.03.2026»): `parse_date_range` берёт только первую дату.
    """
    found: list[DateRange] = []
    for m in _FULL_DATE_RE.finditer(text):
        parsed = parse_date_range(m[0], reference=reference)
        if parsed is not None and parsed not in found:
            found.append(parsed)
    return found
