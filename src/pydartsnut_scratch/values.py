"""Scratch value semantics: numeric coercion, arithmetic and comparison.

Scratch's arithmetic casts both operands to numbers, so ``"10" + 5`` is 15.
Its comparisons compare numerically when both sides parse as numbers and fall
back to case-insensitive string order otherwise, so ``"" == 0`` is true and
``"A" == "a"`` is true. Division by zero gives ``Infinity`` / ``NaN`` the way
JavaScript does, because Scratch reports those strings verbatim.
"""

from __future__ import annotations

import math
import random

NAN = math.nan
INF = math.inf


def to_number(value: object) -> float:
    """Cast the way Scratch's ``Cast.toNumber`` does."""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return NAN


def to_string(value: object) -> str:
    """Cast the way Scratch's ``Cast.toString`` does (JS number formatting)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if value == INF:
            return "Infinity"
        if value == -INF:
            return "-Infinity"
        if value.is_integer():
            return str(int(value))
        return repr(value)
    return str(value)


def to_boolean(value: object) -> bool:
    """Cast the way Scratch's ``Cast.toBoolean`` does."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value != "" and value != "0" and value.lower() != "false"
    if isinstance(value, float) and math.isnan(value):
        return False
    return bool(value)


def compare(left: object, right: object) -> int:
    """-1, 0 or 1 for ``<``, ``=``, ``>``."""
    a, b = to_number(left), to_number(right)
    if not (math.isnan(a) or math.isnan(b)):
        return (a > b) - (a < b)
    sa, sb = to_string(left).lower(), to_string(right).lower()
    return (sa > sb) - (sa < sb)


def add(left: object, right: object) -> float:
    return to_number(left) + to_number(right)


def subtract(left: object, right: object) -> float:
    return to_number(left) - to_number(right)


def multiply(left: object, right: object) -> float:
    return to_number(left) * to_number(right)


def divide(left: object, right: object) -> float:
    a, b = to_number(left), to_number(right)
    if b == 0:
        if a == 0 or math.isnan(a):
            return NAN
        return INF if a > 0 else -INF
    return a / b


def modulo(left: object, right: object) -> float:
    """Scratch's mod is floored: the sign follows the divisor."""
    a, b = to_number(left), to_number(right)
    if b == 0 or math.isnan(a) or math.isnan(b):
        return NAN
    remainder = math.fmod(a, b)
    if remainder / b < 0:
        remainder += b
    return remainder


def round_half_up(value: object) -> float:
    """JS ``Math.round``: ties go towards +Infinity."""
    number = to_number(value)
    if not math.isfinite(number):
        return number
    return math.floor(number + 0.5)


def random_int(low: object, high: object) -> float:
    """``pick random`` is inclusive on both ends."""
    lo, hi = to_number(low), to_number(high)
    if math.isnan(lo) or math.isnan(hi):
        return NAN
    lo, hi = math.floor(lo), math.floor(hi)
    if lo > hi:
        lo, hi = hi, lo
    return float(random.randint(int(lo), int(hi)))
