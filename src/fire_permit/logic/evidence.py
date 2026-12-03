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
5. Страховка: признаки, ошибка в которых ведёт к допуску (склад угля/ГСМ, работы на высоте,
   «работаю один», открытая площадка, устное согласование, отрицание в цитате «да»),
   сверяются с явными словами заявки. При противоречии факт становится «неясно» — сама
   страховка не отказывает и не допускает.

Консервативное значение — то, при котором пункт станет «неясно» (→ ЭСКАЛИРОВАТЬ),
а не «выполнено».
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from fire_permit.logic.dates import DateRange, distinct_full_dates, format_date, parse_date_range
from fire_permit.logic.quantities import Quantity, parse_lengths_m, parse_winds_ms
from fire_permit.models import (
    ApprovalFact,
    DateFact,
    Facts,
    LocationFact,
    NumberFact,
    TextFact,
    TriFact,
    _Fact,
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


def _strongest(found: list[Quantity]) -> Quantity:
    """Наибольшее значение: из «сейчас 4 м/с, по прогнозу до 13 м/с» для П5 важно 13."""
    return max(found, key=lambda q: max(v for v in (q.low, q.high) if v is not None))


def _check_number(
    name: str,
    fact: NumberFact,
    text: str,
    parse: Callable[[str], list[Quantity]],
    notes: list[str],
    *,
    several: Callable[[list[Quantity]], Quantity] | None = None,
) -> NumberFact:
    """Число из ответа модели перечитывается из цитаты.

    `several` — какое из нескольких чисел цитаты брать (для ветра — наибольшее: прогноз и порывы
    учитываются). Без него значение модели должно совпасть с одним из чисел цитаты.
    """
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
    if len(found) > 1 and several is not None:
        q = several(found)
        if not _same(q, fact):
            notes.append(
                f"{name}: модель указала {fact.low}–{fact.high}, в цитате «{quote}» несколько "
                f"значений — берётся наибольшее {q.low}–{q.high}"
            )
        approximate = fact.approximate or q.approximate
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
    several = distinct_full_dates(quote, reference=reference)
    if len(several) > 1:
        span = _span(several)
        notes.append(
            f"дата инструктажа: в цитате «{quote}» несколько разных дат — "
            f"берётся весь промежуток {format_date(span[0])}–{format_date(span[1])}"
        )
        return DateFact(earliest=span[0], latest=span[1], quote=fact.quote)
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


def _span(dates: list[DateRange]) -> DateRange:
    return min(d[0] for d in dates), max(d[1] for d in dates)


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

    explicit: dict[str, object] = {
        "permit_number": permit,
        "briefing_date": _check_date(facts.briefing_date, text, reference, notes),
        "storage_distance_m": _check_number(
            "расстояние до склада", facts.storage_distance_m, text, parse_lengths_m, notes
        ),
        "storage_approval": approval,
        "location": location,
        "wind_speed_ms": _check_number(
            "ветер", facts.wind_speed_ms, text, parse_winds_ms, notes, several=_strongest
        ),
        "height_m": _check_number("высота", facts.height_m, text, parse_lengths_m, notes),
        "injection_suspected": injection,
        **tri,
    }
    cls = type(facts)
    for name in cls.model_fields.keys() - explicit.keys():  # новое поле без явной перепроверки
        explicit[name] = _check_unwired(name, getattr(facts, name), text, notes)
    verified = facts.model_copy(update=explicit)
    verified = _cross_check(verified, text, notes, reference=reference)
    verified = _drop_absent_quotes(verified, text)
    # model_copy не валидирует — прогоняем через схему, чтобы гарантировать инварианты
    return Verified(cls.model_validate(verified.model_dump()), notes)


def _check_unwired(name: str, fact: _Fact, text: str, notes: list[str]) -> _Fact:
    """Поле, для которого в этом модуле нет своей проверки (например, добавлено с новым пунктом).

    Правило по умолчанию — строгое: значение, отличное от «неизвестно», принимается только
    с настоящей цитатой из заявки, а число или дата — ещё и с цифрой в цитате. Иначе поле
    сбрасывается в значение по умолчанию. Так забытая перепроверка не даёт молчаливого допуска.
    """
    default = type(fact)()
    if fact == default or fact.model_copy(update={"quote": None}) == default:
        return fact
    numeric = isinstance(fact, NumberFact | DateFact)
    if quote_in_text(fact.quote, text) and (not numeric or _has_digit(fact.quote)):
        return fact
    if isinstance(fact, TextFact) and quote_in_text(fact.value, text):
        return fact
    notes.append(
        f"{name}: значение без подтверждающей цитаты из заявки — считается неизвестным "
        "(у поля нет отдельной перепроверки)"
    )
    return default


# --- страховка: явные слова заявки против ответа модели ------------------------------------
#
# Цитата может быть настоящей, а значение — неверным («наблюдающий есть» с цитатой «чтобы не
# отвлекать людей»). Проверка цитат такое не ловит, поэтому признаки, ошибка в которых ведёт
# к допуску, сверяются с явными словами заявки. Страховка только снимает уверенность (факт →
# «неясно», работы на высоте → решает человек): сама она не отказывает и не допускает.

_STORAGE_RE = re.compile(
    r"\bгсм\b|горюче-?смазочн\w*|\b(?:угольн|угл)\w*\s+склад\w*|\bсклад\w*\s+(?:\w+\s+)?(?:угл|угол)\w*",
    re.IGNORECASE,
)
_HEIGHT_RE = re.compile(
    r"\bвысот\w*|\bэстакад\w*|\bкрыш\w*|\bкровл\w*|\bлес(?:а|ах|ов)\b|\bподмост\w*|\bвышк\w*"
    r"|\bлестниц\w*|\bстремянк\w*|\bлюльк\w*|\bмачт\w*",
    re.IGNORECASE,
)
_ALONE_RE = re.compile(
    r"\b(?:работа\w*|буду|будет|варю|режу|нахожусь)\s+(?:\w+\s+)?(?:один|одна|сам|одиночк\w*)\b"
    r"|\bв\s+одиночку\b|\bбез\s+наблюдающ\w*"
    r"|\bнаблюдающ\w*\s+(?:нет|не\s+будет|не\s+нужен|отсутству\w*)",
    re.IGNORECASE,
)
# Только слова о месте работ. «На улице» и «снаружи» не берём: в заявках они чаще про погоду
# («на улице штормовой ветер», кейс E09) или про наблюдающего («наблюдающий снаружи»).
_OUTDOOR_RE = re.compile(
    r"\bоткрыт\w*\s+(?:площадк|воздух)\w*|\bпод\s+открытым\s+небом|\bво\s+дворе\b",
    re.IGNORECASE,
)
_ORAL_RE = re.compile(r"\bустн\w*|\bпо\s+телефону\b|\bна\s+словах\b", re.IGNORECASE)
_NEGATION_RE = re.compile(
    r"\bнет\b|\bбез\b|\bотсутству\w*|\bзабыл\w*"
    r"|\bне\s+(?:взял\w*|будет|имеется|оформлен\w*|получен\w*|указан\w*|прош[её]л\w*)",
    re.IGNORECASE,
)


# Отрицание или отсутствие рядом с признаком («склад ГСМ давно вывезен», «без подъёма на высоту»,
# «под крышей») — признак не утверждается, страховка молчит и решает ответ модели. «Рядом» —
# до трёх слов до и после признака в той же части фразы (до запятой, точки, тире и т. п.);
# слова об отсутствии склада («вывезен», «ликвидирован») — во всём предложении.
_NEG_WORDS = re.compile(r"\b(?:не|нет|без|ни|отсутству\w*|никак\w*)\b", re.IGNORECASE)
_REMOVED = re.compile(
    r"\b(?:вывезен\w*|вывезли|убран\w*|убрали|ликвидирован\w*|ликвидировали|демонтирован\w*"
    r"|демонтировали|перенес[её]н\w*|перенесли|снес[её]н\w*|снесли|бывш\w*)\b",
    re.IGNORECASE,
)
_BELOW = re.compile(r"\bпод\b", re.IGNORECASE)  # «под эстакадой», «под крышей» — не на высоте
_CLAUSE_BREAK = re.compile(r"[.,;:!?()\n]|\s[—–-]\s")
_WINDOW_WORDS = 3


def _context(text: str, m: re.Match[str]) -> tuple[str, str]:
    """До трёх слов до и после совпадения — в пределах той же части фразы."""
    left = _CLAUSE_BREAK.split(text[: m.start()])[-1].split()[-_WINDOW_WORDS:]
    right = _CLAUSE_BREAK.split(text[m.end() :])[0].split()[:_WINDOW_WORDS]
    return " ".join(left), " ".join(right)


def _affirmed(
    pattern: re.Pattern[str],
    text: str,
    *near: re.Pattern[str],
    in_sentence: re.Pattern[str] | None = None,
) -> re.Match[str] | None:
    """Первое упоминание признака без отрицания или отсутствия рядом; None, если таких нет.

    `near` и общие отрицания ищутся в узком окне (они часто относятся к другому: «склад ГСМ
    рядом, ветра нет»); `in_sentence` — во всём предложении («склад ГСМ, что был рядом,
    давно вывезен»).
    """
    for m in pattern.finditer(text):
        left, right = _context(text, m)
        around = f"{left} {right}"
        if _NEG_WORDS.search(around) or any(p.search(around) for p in near):
            continue
        if in_sentence is not None and in_sentence.search(_sentence(text, m)):
            continue
        return m
    return None


def _sentence(text: str, m: re.Match[str]) -> str:
    start = text.rfind(".", 0, m.start()) + 1
    end_dot = text.find(".", m.end())
    end = len(text) if end_dot == -1 else end_dot + 1
    return text[start:end].strip()


# Части фразы для дат: точка внутри «03.09.2026» — не граница.
_DATE_CLAUSE_BREAK = re.compile(r"[,;:!?()\n]|\.(?!\d)|\s[—–-]\s")
_BRIEFING_RE = re.compile(r"\bинструктаж\w*", re.IGNORECASE)


def _briefing_dates(text: str, reference: date) -> list[DateRange]:
    """Разные даты с годом в тех частях фраз, где сказано об инструктаже."""
    found: list[DateRange] = []
    for clause in _DATE_CLAUSE_BREAK.split(text):
        if _BRIEFING_RE.search(clause):
            for d in distinct_full_dates(clause, reference=reference):
                if d not in found:
                    found.append(d)
    return found


def _cross_check(facts: Facts, text: str, notes: list[str], *, reference: date) -> Facts:
    update: dict[str, object] = {}

    briefing = facts.briefing_date
    if briefing.known and briefing.earliest is not None and briefing.latest is not None:
        dates = _briefing_dates(text, reference)
        span = _span([*dates, (briefing.earliest, briefing.latest)])
        if len(dates) > 1 and span != (briefing.earliest, briefing.latest):
            notes.append(
                "страховка: в заявке несколько разных дат инструктажа "
                f"({', '.join(format_date(d[0]) for d in dates)}) — "
                f"берётся весь промежуток {format_date(span[0])}–{format_date(span[1])}"
            )
            update["briefing_date"] = DateFact(
                earliest=span[0], latest=span[1], quote=briefing.quote
            )

    if (
        not facts.storage_distance_m.known
        and facts.storage_nearby.value != "yes"
        and (m := _affirmed(_STORAGE_RE, text, in_sentence=_REMOVED))
    ):
        fragment = _sentence(text, m)
        notes.append(
            f"страховка: в заявке упомянут склад угля или ГСМ («{fragment}»), а модель — нет"
        )
        update["storage_nearby"] = TriFact(value="yes", quote=fragment)

    if (
        not facts.height_m.known
        and facts.elevated_work.value != "yes"
        and (m := _affirmed(_HEIGHT_RE, text, _BELOW))
    ):
        fragment = _sentence(text, m)
        notes.append(
            f"страховка: в заявке есть признак работ на высоте («{fragment}»), а модель — нет"
        )
        update["elevated_work"] = TriFact(value="yes", quote=fragment)

    if facts.observer.value == "yes" and (m := _affirmed(_ALONE_RE, text)):
        notes.append(
            f"страховка: модель указала наблюдающего, но в заявке «{_sentence(text, m)}» — "
            "наличие наблюдающего считается неясным"
        )
        update["observer"] = TriFact(value="unknown", quote=facts.observer.quote)

    if facts.location.value == "indoor" and (m := _affirmed(_OUTDOOR_RE, text)):
        notes.append(
            f"страховка: место работ — помещение по модели, но в заявке «{_sentence(text, m)}» — "
            "место работ считается неясным"
        )
        update["location"] = LocationFact(value="unknown", quote=facts.location.quote)

    approval = facts.storage_approval
    if approval.value == "written" and (m := _affirmed(_ORAL_RE, text)):
        notes.append(
            f"страховка: согласование письменное по модели, но в заявке «{_sentence(text, m)}» — "
            "форма согласования считается неясной"
        )
        update["storage_approval"] = ApprovalFact(value="unclear", quote=approval.quote)

    for name, label in (
        ("extinguisher", "огнетушитель"),
        ("observer", "наблюдающий"),
        ("height_permit", "допуск на высоту"),
    ):
        fact = update.get(name, getattr(facts, name))
        if (
            isinstance(fact, TriFact)
            and fact.value == "yes"
            and fact.quote
            and _NEGATION_RE.search(fact.quote)
        ):
            notes.append(
                f"страховка: {label} — «да» по модели, но в цитате «{fact.quote}» отрицание — "
                "считается неясным"
            )
            update[name] = TriFact(value="unknown", quote=fact.quote)

    return facts.model_copy(update=update) if update else facts


def _drop_absent_quotes(facts: Facts, text: str) -> Facts:
    """Цитаты, которых нет в заявке, не должны попасть в объяснение для работника.

    Выдуманная цитата остаётся только в заметках проверки (и в журнале).
    """
    update = {}
    for name in type(facts).model_fields:
        fact = getattr(facts, name)
        if fact.quote and not quote_in_text(fact.quote, text):
            update[name] = fact.model_copy(update={"quote": None})
    return facts.model_copy(update=update) if update else facts
