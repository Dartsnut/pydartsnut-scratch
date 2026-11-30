"""Scratch value semantics: the casting rules the tracer must not drift on."""

from __future__ import annotations

import math

import pytest

from pydartsnut_scratch import values


def test_arithmetic_casts_strings_like_scratch():
    assert values.add("10", 5) == 15
    assert values.to_string(values.add("10", 5)) == "15"
    assert values.subtract("7", "2.5") == 4.5


def test_division_by_zero_reports_infinity():
    assert values.divide(1, 0) == math.inf
    assert values.divide(-1, 0) == -math.inf
    assert math.isnan(values.divide(0, 0))
    assert values.to_string(values.divide(1, 0)) == "Infinity"


def test_empty_string_equals_zero():
    assert values.compare("", 0) == 0
    assert values.to_string(values.compare("", 0)) == "0"


def test_string_comparison_ignores_case():
    assert values.compare("ABC", "abc") == 0
    assert values.compare("b", "a") > 0


def test_boolean_casting_matches_scratch():
    assert values.to_boolean("0") is False
    assert values.to_boolean("false") is False
    assert values.to_boolean("") is False
    assert values.to_boolean("0.0") is True


def test_pick_random_is_inclusive_and_seeded():
    import random

    random.seed(7)
    seen = {values.random_int(1, 3) for _ in range(200)}
    assert seen == {1.0, 2.0, 3.0}
    random.seed(7)
    swapped = values.random_int(5, 1)
    random.seed(7)
    assert swapped == values.random_int(1, 5)


def test_modulo_follows_the_divisor_sign():
    assert values.modulo(-7, 3) == 2
    assert values.modulo(7, -3) == -2


def test_round_ties_go_up():
    assert values.round_half_up(2.5) == 3
    assert values.round_half_up(-2.5) == -2


@pytest.mark.parametrize("value", ["hello", "5px"])
def test_non_numeric_is_nan(value):
    assert math.isnan(values.to_number(value))
