"""Сравнение интервала значений с порогом в тройной логике.

Значение известно как интервал `[low, high]`; `None` — открытая граница. Ответ:
`yes` — условие верно для всего интервала, `no` — неверно ни для одной точки,
`unknown` — интервал пересекает порог (точности заявки не хватает).
Работает для любых сравнимых значений: чисел и дат.
"""

from __future__ import annotations

from typing import Any, Protocol

from fire_permit.models import Tri


class _Comparable(Protocol):
    # `Any`, а не `object`: у float и date аргумент сравнения — свой тип, а не любой объект.
    def __lt__(self, other: Any, /) -> bool: ...
    def __le__(self, other: Any, /) -> bool: ...


def _tri(all_true: bool, none_true: bool) -> Tri:
    if all_true:
        return "yes"
    if none_true:
        return "no"
    return "unknown"


def exceeds[T: _Comparable](
    low: T | None, high: T | None, threshold: T, *, inclusive: bool = False
) -> Tri:
    """Значение > threshold (при inclusive: >=)?"""
    if inclusive:
        return _tri(
            low is not None and threshold <= low,
            high is not None and high < threshold,
        )
    return _tri(
        low is not None and threshold < low,
        high is not None and high <= threshold,
    )


def below[T: _Comparable](
    low: T | None, high: T | None, threshold: T, *, inclusive: bool = False
) -> Tri:
    """Значение < threshold (при inclusive: <=)?"""
    if inclusive:
        return _tri(
            high is not None and high <= threshold,
            low is not None and threshold < low,
        )
    return _tri(
        high is not None and high < threshold,
        low is not None and threshold <= low,
    )


def widen(
    low: float | None, high: float | None, *, approximate: bool, tolerance: float
) -> tuple[float | None, float | None]:
    """Расширить приблизительное значение («около 10 м») на долю tolerance в обе стороны."""
    if not 0 <= tolerance < 1:
        raise ValueError(f"tolerance должна быть в [0, 1), получено {tolerance}")
    if not approximate:
        return low, high
    return (
        None if low is None else low * (1 - tolerance),
        None if high is None else high * (1 + tolerance),
    )
