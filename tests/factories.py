"""Конструкторы фактов для тестов. `good()` — заявка, проходящая все пункты."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from fire_permit.models import (
    ApprovalFact,
    DateFact,
    Facts,
    LocationFact,
    NumberFact,
    TextFact,
    TriFact,
)
from fire_permit.regulation import load_regulation

REPO_ROOT = Path(__file__).resolve().parents[1]
REGULATION = load_regulation(REPO_ROOT / "config" / "regulation.yaml")
# Пункты, которые перечисляет ДОПУСТИТЬ: все включённые, кроме П7 (П7 — только при неясности).
# Из регламента, а не списком: новый пункт не ломает тесты, которые его не касаются.
ADMIT_RULES = [r.id for r in REGULATION.rules if r.enabled and r.id != "П7"]
ALL_RULES = {r.id for r in REGULATION.rules if r.enabled}


def tri(value: str = "unknown", quote: str | None = None) -> TriFact:
    return TriFact(value=value, quote=quote)  # type: ignore[arg-type]


def num(low: float | None, high: float | None = None, *, approx: bool = False) -> NumberFact:
    return NumberFact(low=low, high=low if high is None else high, approximate=approx)


def on(y: int, m: int, d: int) -> DateFact:
    return DateFact(earliest=date(y, m, d), latest=date(y, m, d))


def between(a: date | None, b: date | None) -> DateFact:
    return DateFact(earliest=a, latest=b)


def permit(value: str | None) -> TextFact:
    return TextFact(value=value, quote=value)


def approval(value: str) -> ApprovalFact:
    return ApprovalFact(value=value)  # type: ignore[arg-type]


def location(value: str) -> LocationFact:
    return LocationFact(value=value)  # type: ignore[arg-type]


def good(**overrides: object) -> Facts:
    base: dict[str, object] = {
        "permit_number": permit("НД-1"),
        "briefing_date": on(2026, 9, 1),
        "storage_nearby": tri("no"),
        "storage_distance_m": NumberFact(),
        "storage_approval": approval("none"),
        "extinguisher": tri("yes"),
        "observer": tri("yes"),
        "observer_is_worker": tri("no"),
        "location": location("indoor"),
        "wind_speed_ms": NumberFact(),
        "height_m": NumberFact(),
        "elevated_work": tri("no"),
        "height_permit": tri("unknown"),
        "injection_suspected": tri("no"),
    }
    base.update(overrides)
    return Facts.model_validate(base)
