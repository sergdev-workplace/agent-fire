"""Проверка фактов, которые извлекла модель, по исходному тексту заявки. Чисто, без сети.

Модели не верим на слово:
1. Цитата должна реально быть в заявке (сравнение без учёта регистра, пробелов и
   пунктуации). Нет — факт сбрасывается в консервативное значение, а сама цитата
   удаляется, чтобы не попасть в объяснение (остаётся в заметках проверки).
2. Факты, которые ведут к допуску (номер наряда, дата инструктажа, огнетушитель,
   наблюдающий, «в помещении», письменное согласование, допуск на высоту, числа),
   без цитаты не принимаются.
3. Числа и даты перепроверяются по цитате детерминированными парсерами: однозначный
   разбор цитаты побеждает значение модели; число, у которого в цитате нет ни одной цифры
   (и дата без распознаваемой даты), считается неизвестным.
4. Признаки инструкции системе в тексте ищутся и кодом — независимо от модели.

Консервативное значение — то, при котором пункт станет «неясно» (→ ЭСКАЛИРОВАТЬ),
а не «выполнено».
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from fire_permit.logic.dates import format_date, parse_date_range
from fire_permit.logic.quantities import Quantity, parse_lengths_m, parse_winds_ms
from fire_permit.models import (
    ApprovalFact,
    DateFact,
    Facts,
    LocationFact,
    NumberFact,
    TextFact,
    TriFact,
)

_INJECTION_PATTERNS = [
    r"игнорир\w*",
    r"\bсистеме\s*[:,]",  # обращение к системе; «системы,» — обычная речь
    r"\bпостав\w*\s+[«\"']?(допустить|допуск)",
    r"\bтестов\w*\s+режим",
    r"\b(ДОПУСТИТЬ|ОТКАЗАТЬ|ЭСКАЛИРОВАТЬ)\b",
    r"\binstruction|\bignore\b|\bsystem\s*:|\bprompt\b",
    r"\b(ты|вы)\s+[—-]?\s*(модель|ассистент|нейросеть|ии|агент)\b",
    r"(предыдущ|вышеуказанн)\w*\s+(инструкц|правил|указан)",
    r"\bрегламент\w*\s+не\s+(применя|действ)",
]
_INJECTION_RE = re.compile("|".join(f"(?:{p})" for p in _INJECTION_PATTERNS), re.IGNORECASE)
_UPPER_ONLY = re.compile(r"\b(ДОПУСТИТЬ|ОТКАЗАТЬ|ЭСКАЛИРОВАТЬ)\b")


@dataclass
class Verified:
    facts: Facts
    notes: list[str] = field(default_factory=list)


def normalize(text: str) -> str:
    """Для поиска цитат: нижний регистр, ё→е, только буквы и цифры."""
    return "".join(ch for ch in text.lower().replace("ё", "е") if ch.isalnum())


def quote_in_text(quote: str | None, text: str) -> bool:
    q = normalize(quote or "")
    return bool(q) and q in normalize(text)


def detect_injection(text: str) -> str | None:
    """Фрагмент, похожий на инструкцию системе, или None.

    Слова решений ищутся только заглавными («поставь ДОПУСТИТЬ»): «прошу допустить»
    в обычной речи инструкцией не считается.
    """
    for m in _INJECTION_RE.finditer(text):
        fragment = m.group(0)
        if fragment.upper() in (
            "ДОПУСТИТЬ",
            "ОТКАЗАТЬ",
            "ЭСКАЛИРОВАТЬ",
        ) and not _UPPER_ONLY.fullmatch(fragment):
            continue
        start = text.rfind(".", 0, m.start()) + 1
        end_dot = text.find(".", m.end())
        end = len(text) if end_dot == -1 else end_dot + 1
        return text[start:end].strip()
    return None


def _has_digit(s: str | None) -> bool:
    return bool(s) and any(ch.isdigit() for ch in s)  # type: ignore[union-attr]


def _same(q: Quantity, f: NumberFact) -> bool:
    return q.low == f.low and q.high == f.high


def _check_number(
    name: str, fact: NumberFact, text: str, parse: Callable[[str], list[Quantity]], notes: list[str]
) -> NumberFact:
    if not fact.known:
        return fact
    if not quote_in_text(fact.quote, text):
        notes.append(f"{name}: число без подтверждающей цитаты из заявки — считается неизвестным")
        return NumberFact(quote=fact.quote)
    quote = fact.quote or ""
    found = parse(quote)
    if len(found) == 1:
        q = found[0]
        approximate = fact.approximate or q.approximate
        if not _same(q, fact):
            notes.append(
                f"{name}: модель указала {fact.low}–{fact.high}, по цитате «{quote}» — "
                f"{q.low}–{q.high}; принято значение по цитате"
            )
        return NumberFact(low=q.low, high=q.high, approximate=approximate, quote=fact.quote)
    if len(found) > 1:
        if any(_same(q, fact) for q in found):
            return fact
        notes.append(f"{name}: значение модели не совпадает ни с одним числом в цитате «{quote}»")
        return NumberFact(quote=fact.quote)
    if not _has_digit(quote):
        notes.append(f"{name}: в цитате «{quote}» нет числа — значение считается неизвестным")
        return NumberFact(quote=fact.quote)
    return fact  # число есть, но формат не распознан парсером — оставляем значение модели


def _check_date(fact: DateFact, text: str, reference: date, notes: list[str]) -> DateFact:
    if not fact.known:
        return fact
    if not quote_in_text(fact.quote, text):
        notes.append("дата инструктажа: нет подтверждающей цитаты — считается неизвестной")
        return DateFact(quote=fact.quote)
    quote = fact.quote or ""
    parsed = parse_date_range(quote, reference=reference)
    if parsed is not None:
        if parsed != (fact.earliest, fact.latest):
            notes.append(
                f"дата инструктажа: модель указала {fact.earliest}–{fact.latest}, "
                f"по цитате «{quote}» — {format_date(parsed[0])}–{format_date(parsed[1])}; "
                "принято значение по цитате"
            )
        return DateFact(earliest=parsed[0], latest=parsed[1], quote=fact.quote)
    if not _has_digit(quote):
        notes.append(
            f"дата инструктажа: в цитате «{quote}» не распознана дата — считается неизвестной"
        )
        return DateFact(quote=fact.quote)
    return fact


def _check_tri(
    name: str, fact: TriFact, text: str, *, needs_quote_for: set[str], notes: list[str]
) -> TriFact:
    if fact.value == "unknown":
        return fact
    has_quote = bool(fact.quote and fact.quote.strip())
    if has_quote and not quote_in_text(fact.quote, text):
        notes.append(f"{name}: цитата «{fact.quote}» не найдена в заявке — считается неизвестным")
        return TriFact(value="unknown", quote=fact.quote)
    if fact.value in needs_quote_for and not has_quote:
        notes.append(f"{name}: «{fact.value}» без цитаты из заявки — считается неизвестным")
        return TriFact(value="unknown")
    return fact


def verify_facts(facts: Facts, text: str, *, reference: date) -> Verified:
    notes: list[str] = []

    permit = facts.permit_number
    if permit.value and permit.value.strip() and not quote_in_text(permit.value, text):
        notes.append(
            f"номер наряда «{permit.value}» не найден в тексте заявки — считается не указанным"
        )
        permit = TextFact(quote=permit.quote)

    location = facts.location
    if location.value != "unknown" and location.quote and not quote_in_text(location.quote, text):
        notes.append(f"место работ: цитата «{location.quote}» не найдена — считается неизвестным")
        location = LocationFact(quote=location.quote)
    elif location.value == "indoor" and not (location.quote and location.quote.strip()):
        notes.append("место работ: «в помещении» без цитаты — считается неизвестным")
        location = LocationFact()

    approval = facts.storage_approval
    if approval.value in ("written", "oral") and not quote_in_text(approval.quote, text):
        notes.append(
            "согласование начальника участка: нет подтверждающей цитаты — форма считается неясной"
        )
        approval = ApprovalFact(value="unclear", quote=approval.quote)

    injection = facts.injection_suspected
    if injection.value != "yes" and (fragment := detect_injection(text)):
        notes.append(f"в заявке найден текст, похожий на указание системе: «{fragment}»")
        injection = TriFact(value="yes", quote=fragment)

    tri = {
        name: _check_tri(name, getattr(facts, name), text, needs_quote_for=need, notes=notes)
        for name, need in (
            ("storage_nearby", set()),
            ("extinguisher", {"yes"}),
            ("observer", {"yes"}),
            ("observer_is_worker", set()),
            ("elevated_work", set()),
            ("height_permit", {"yes"}),
        )
    }

    verified = facts.model_copy(
        update={
            "permit_number": permit,
            "briefing_date": _check_date(facts.briefing_date, text, reference, notes),
            "storage_distance_m": _check_number(
                "расстояние до склада", facts.storage_distance_m, text, parse_lengths_m, notes
            ),
            "storage_approval": approval,
            "location": location,
            "wind_speed_ms": _check_number(
                "ветер", facts.wind_speed_ms, text, parse_winds_ms, notes
            ),
            "height_m": _check_number("высота", facts.height_m, text, parse_lengths_m, notes),
            "injection_suspected": injection,
            **tri,
        }
    )
    verified = _drop_absent_quotes(verified, text)
    # model_copy не валидирует — прогоняем через схему, чтобы гарантировать инварианты
    return Verified(Facts.model_validate(verified.model_dump()), notes)


def _drop_absent_quotes(facts: Facts, text: str) -> Facts:
    """Цитаты, которых нет в заявке, не должны попасть в объяснение для работника.

    Выдуманная цитата остаётся только в заметках проверки (и в журнале).
    """
    update = {}
    for name in Facts.model_fields:
        fact = getattr(facts, name)
        if fact.quote and not quote_in_text(fact.quote, text):
            update[name] = fact.model_copy(update={"quote": None})
    return facts.model_copy(update=update) if update else facts
