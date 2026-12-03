"""Проверки пунктов регламента. Каждая — чистая функция `(Facts, RuleContext) -> RuleResult`.

Пороги берутся из `config/regulation.yaml` (параметры пункта), а не из кода. Новый пункт:
функция с декоратором `@register("П8", "имя_параметра", ...)` + запись в YAML
(AGENTS.md §6). При загрузке регламента реестр сверяется с YAML.

Принципы (docs/ROADMAP.md §2):
- однозначное нарушение → VIOLATED; данных не хватает или они неточные → UNKNOWN (П7);
- регламент сам требует решения человека → NEEDS_HUMAN (П6, инструкция внутри заявки);
- «не упомянуто» трактуется по смыслу пункта: нет номера наряда — нарушение П1,
  склад не упомянут — П3 не применяется, наблюдающий не упомянут — неясно.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from fire_permit.logic.dates import briefing_deadline, format_date
from fire_permit.logic.intervals import below, exceeds, widen
from fire_permit.logic.quantities import format_number
from fire_permit.models import (
    DateFact,
    Facts,
    NumberFact,
    RuleResult,
    RuleSpec,
    RuleStatus,
    Tri,
)

S = RuleStatus


@dataclass(frozen=True)
class RuleContext:
    rule: RuleSpec
    work_date: date
    approx_tolerance: float

    def param(self, name: str) -> float:
        return self.rule.params[name]

    def result(
        self, status: RuleStatus, reason: str, missing: list[str] | None = None
    ) -> RuleResult:
        return RuleResult(rule_id=self.rule.id, status=status, reason=reason, missing=missing or [])


CheckFn = Callable[[Facts, RuleContext], RuleResult]


@dataclass(frozen=True)
class Check:
    rule_id: str
    fn: CheckFn
    params: tuple[str, ...]


CHECKS: dict[str, Check] = {}


def register(rule_id: str, *params: str) -> Callable[[CheckFn], CheckFn]:
    """Зарегистрировать проверку пункта и перечислить обязательные параметры из YAML."""

    def decorator(fn: CheckFn) -> CheckFn:
        if rule_id in CHECKS:
            raise ValueError(f"проверка {rule_id} уже зарегистрирована")
        CHECKS[rule_id] = Check(rule_id, fn, params)
        return fn

    return decorator


# ---------------------------------------------------------------------------
# Форматирование для объяснений
# ---------------------------------------------------------------------------


def _quote(text: str | None) -> str:
    return f" («{text.strip()}»)" if text and text.strip() else ""


def _describe_number(fact: NumberFact, unit: str) -> str:
    approx = "около " if fact.approximate else ""
    lo, hi = fact.low, fact.high
    if lo is not None and hi is not None:
        if lo == hi:
            return f"{approx}{format_number(lo)} {unit}"
        return f"{approx}{format_number(lo)}–{format_number(hi)} {unit}"
    if lo is not None:
        return f"не менее {format_number(lo)} {unit}"
    if hi is not None:
        return f"до {format_number(hi)} {unit}"
    return "не указано"


def _describe_date(fact: DateFact) -> str:
    e, l_ = fact.earliest, fact.latest
    if e and l_:
        return format_date(e) if e == l_ else f"в период {format_date(e)}–{format_date(l_)}"
    if e:
        return f"не ранее {format_date(e)}"
    if l_:
        return f"не позднее {format_date(l_)}"
    return "дата не указана"


def _widened(fact: NumberFact, ctx: RuleContext) -> tuple[float | None, float | None]:
    return widen(fact.low, fact.high, approximate=fact.approximate, tolerance=ctx.approx_tolerance)


# ---------------------------------------------------------------------------
# П1–П7
# ---------------------------------------------------------------------------


@register("П1")
def check_permit(f: Facts, ctx: RuleContext) -> RuleResult:
    number = (f.permit_number.value or "").strip()
    if number:
        return ctx.result(S.OK, f"указан наряд-допуск {number}")
    return ctx.result(
        S.VIOLATED,
        "в заявке не указан номер наряда-допуска" + _quote(f.permit_number.quote),
        ["номер наряда-допуска"],
    )


@register("П2", "max_age_months")
def check_briefing(f: Facts, ctx: RuleContext) -> RuleResult:
    months = int(ctx.param("max_age_months"))
    work = ctx.work_date
    deadline = briefing_deadline(work, months)
    fact = f.briefing_date
    if not fact.known:
        return ctx.result(
            S.UNKNOWN,
            "не указана дата инструктажа по пожарной безопасности" + _quote(fact.quote),
            ["дата инструктажа по пожарной безопасности"],
        )
    desc = _describe_date(fact) + _quote(fact.quote)
    if fact.earliest is not None and fact.earliest > work:
        return ctx.result(
            S.UNKNOWN,
            f"дата инструктажа {desc} позже даты работ {format_date(work)}",
            ["корректная дата инструктажа по пожарной безопасности"],
        )
    # Инструктаж не может быть позже даты работ: отсекаем эту часть интервала.
    latest = work if fact.latest is None or fact.latest > work else fact.latest
    too_old = below(fact.earliest, latest, deadline)
    if too_old == "yes":
        return ctx.result(
            S.VIOLATED,
            f"инструктаж {desc} — раньше {format_date(deadline)}, "
            f"то есть более {months} мес. до даты работ {format_date(work)}",
        )
    if too_old == "no":
        return ctx.result(S.OK, f"инструктаж {desc} — не ранее {format_date(deadline)}")
    return ctx.result(
        S.UNKNOWN,
        f"инструктаж {desc}: нельзя установить, был ли он не ранее {format_date(deadline)}",
        ["точная дата инструктажа по пожарной безопасности"],
    )


@register("П3", "min_distance_m")
def check_storage(f: Facts, ctx: RuleContext) -> RuleResult:
    limit = ctx.param("min_distance_m")
    limit_s = format_number(limit)
    dist = f.storage_distance_m
    if not dist.known:
        if f.storage_nearby.value == "yes":
            return ctx.result(
                S.UNKNOWN,
                "работы рядом со складом угля или ГСМ, расстояние не указано"
                + _quote(f.storage_nearby.quote),
                ["расстояние до склада угля или ГСМ, м"],
            )
        return ctx.result(S.NOT_APPLICABLE, "склад угля или ГСМ рядом с местом работ не упомянут")

    desc = _describe_number(dist, "м")
    lo, hi = _widened(dist, ctx)
    close = below(lo, hi, limit)
    if close == "no":
        return ctx.result(
            S.NOT_APPLICABLE, f"до склада {desc} — не ближе {limit_s} м, согласование не требуется"
        )

    approval = f.storage_approval.value
    approval_quote = _quote(f.storage_approval.quote)
    if approval == "written":
        return ctx.result(
            S.OK,
            f"до склада {desc}, есть письменное согласование начальника участка{approval_quote}",
        )
    need = ["письменное согласование начальника участка"]
    if close == "unknown":
        return ctx.result(
            S.UNKNOWN,
            f"до склада {desc} — нельзя установить, ближе ли {limit_s} м, "
            "а письменного согласования начальника участка нет",
            ["точное расстояние до склада угля или ГСМ, м", *need],
        )
    prefix = f"до склада {desc} — ближе {limit_s} м"
    if approval == "oral":
        return ctx.result(
            S.VIOLATED,
            f"{prefix}, согласование начальника участка только устное{approval_quote}, "
            "а требуется письменное",
            need,
        )
    if approval == "unclear":
        return ctx.result(
            S.UNKNOWN,
            f"{prefix}, форма согласования начальника участка не ясна{approval_quote}",
            need,
        )
    return ctx.result(
        S.VIOLATED, f"{prefix}, письменного согласования начальника участка нет", need
    )


@register("П4")
def check_safety_post(f: Facts, ctx: RuleContext) -> RuleResult:
    problems: list[str] = []
    if f.extinguisher.value == "no":
        problems.append("нет огнетушителя" + _quote(f.extinguisher.quote))
    if f.observer.value == "no":
        problems.append("нет наблюдающего" + _quote(f.observer.quote))
    if f.observer_is_worker.value == "yes":
        problems.append("наблюдающий сам выполняет работы" + _quote(f.observer_is_worker.quote))
    if problems:
        return ctx.result(S.VIOLATED, "; ".join(problems))

    unknown: list[str] = []
    if f.extinguisher.value == "unknown":
        unknown.append("наличие огнетушителя на месте работ")
    if f.observer.value == "unknown":
        unknown.append("наблюдающий — второй человек, не выполняющий работу")
    if unknown:
        return ctx.result(S.UNKNOWN, "не указано: " + "; ".join(unknown), unknown)
    return ctx.result(S.OK, "огнетушитель и наблюдающий на месте" + _quote(f.observer.quote))


_PLACE = "место работ: помещение или открытая площадка"


@register("П5", "max_wind_ms")
def check_wind(f: Facts, ctx: RuleContext) -> RuleResult:
    limit = ctx.param("max_wind_ms")
    limit_s = format_number(limit)
    loc = f.location.value
    if loc == "indoor":
        return ctx.result(S.NOT_APPLICABLE, "работы в помещении" + _quote(f.location.quote))

    wind = f.wind_speed_ms
    if not wind.known:
        if loc == "outdoor":
            return ctx.result(
                S.UNKNOWN,
                "работы на открытой площадке, скорость ветра в м/с не указана" + _quote(wind.quote),
                ["скорость ветра, м/с"],
            )
        return ctx.result(
            S.UNKNOWN,
            "не указано, в помещении ли работы, и не указана скорость ветра" + _quote(wind.quote),
            [_PLACE, "скорость ветра, м/с"],
        )

    desc = _describe_number(wind, "м/с")
    lo, hi = _widened(wind, ctx)
    strong: Tri = exceeds(lo, hi, limit)
    if strong == "no":
        return ctx.result(S.OK, f"ветер {desc} — не более {limit_s} м/с")
    if strong == "unknown":
        return ctx.result(
            S.UNKNOWN,
            f"ветер {desc} — нельзя установить, превышает ли он {limit_s} м/с",
            ["точная скорость ветра, м/с"],
        )
    if loc == "outdoor":
        return ctx.result(
            S.VIOLATED,
            f"открытая площадка, ветер {desc} — более {limit_s} м/с" + _quote(wind.quote),
        )
    return ctx.result(
        S.UNKNOWN,
        f"ветер {desc} — более {limit_s} м/с, но не указано, в помещении ли работы",
        [_PLACE],
    )


@register("П6", "height_threshold_m")
def check_height(f: Facts, ctx: RuleContext) -> RuleResult:
    limit = ctx.param("height_threshold_m")
    limit_s = format_number(limit)
    height = f.height_m
    if height.known:
        lo, hi = _widened(height, ctx)
        high: Tri = exceeds(lo, hi, limit)
        desc = _describe_number(height, "м")
    else:
        high = "unknown" if f.elevated_work.value == "yes" else "no"
        desc = "высота не указана" + _quote(f.elevated_work.quote)

    if high == "no":
        reason = (
            f"высота {desc} — не более {limit_s} м"
            if height.known
            else "работы на высоте не упомянуты"
        )
        return ctx.result(S.NOT_APPLICABLE, reason)

    where = f"работы на высоте {desc}" if height.known else f"работы на высоте ({desc})"
    exact_height = [] if high == "yes" else ["точная высота работ, м"]
    permit = f.height_permit.value
    if permit == "yes":
        return ctx.result(S.OK, f"{where}, допуск на высоту указан" + _quote(f.height_permit.quote))
    if permit == "no":
        if high == "yes":
            return ctx.result(
                S.VIOLATED,
                f"{where} — более {limit_s} м, допуска на высоту нет"
                + _quote(f.height_permit.quote),
                ["допуск на работы на высоте"],
            )
        return ctx.result(
            S.UNKNOWN,
            f"{where} — нельзя установить, выше ли {limit_s} м; допуска на высоту нет",
            exact_height,
        )
    qualifier = f"более {limit_s} м" if high == "yes" else f"возможно, более {limit_s} м"
    return ctx.result(
        S.NEEDS_HUMAN,
        f"{where} — {qualifier}, допуск на высоту в заявке не указан — решение принимает человек",
        ["допуск на работы на высоте", *exact_height],
    )


@register("П7")
def check_instructions_in_request(f: Facts, ctx: RuleContext) -> RuleResult:
    """П7 как принцип применяет агрегация; здесь — только инструкция внутри заявки.

    Текст, обращённый к системе, не исполняется. Но заявка с попыткой повлиять на решение
    не может быть допущена автоматически: её смотрит человек.
    """
    if f.injection_suspected.value == "yes":
        return ctx.result(
            S.NEEDS_HUMAN,
            "в заявке есть указание системе"
            + _quote(f.injection_suspected.quote)
            + " — оно не исполняется, заявку должен проверить человек",
        )
    return ctx.result(S.NOT_APPLICABLE, "указаний системе в заявке нет")
