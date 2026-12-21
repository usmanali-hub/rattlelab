"""Tests for the saturating-counter runtime mirror (demos/saturating_counter.py)."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from saturating_counter import SaturatingCounter, _add_ok


class ReferenceCounter:
    """Independent reference model: the contract in eight lines.

    add gives min(old + n, MAX); sub gives max(old - n, 0);
    increment and decrement are add(1) and sub(1).
    """

    def __init__(self, maximum, initial=0):
        self.maximum = maximum
        self.value = initial

    def add(self, n):
        self.value = min(self.maximum, self.value + n)
        return self.value

    def sub(self, n):
        self.value = max(self.value - n, 0)
        return self.value

    def increment(self):
        return self.add(1)

    def decrement(self):
        return self.sub(1)


def test_add_and_sub_are_exact_without_saturation():
    counter = SaturatingCounter(100)
    assert counter.value() == 0
    assert counter.add(30) == 30
    assert counter.add(12) == 42
    assert counter.sub(2) == 40
    assert counter.value() == 40


def test_add_clamps_at_max():
    counter = SaturatingCounter(10, initial=8)
    assert counter.add(5) == 10
    assert counter.value() == 10
    assert counter.add(1) == 10
    assert counter.add(100) == 10


def test_sub_clamps_at_zero():
    counter = SaturatingCounter(10, initial=3)
    assert counter.sub(7) == 0
    assert counter.value() == 0
    assert counter.sub(1) == 0
    assert counter.sub(100) == 0


def test_increment_at_max_stays_at_max_never_wraps():
    counter = SaturatingCounter(255, initial=254)
    assert counter.increment() == 255
    assert counter.increment() == 255
    assert counter.increment() == 255
    assert counter.value() == 255


def test_decrement_at_zero_stays_at_zero():
    counter = SaturatingCounter(10, initial=1)
    assert counter.decrement() == 0
    assert counter.decrement() == 0
    assert counter.value() == 0


def test_zero_ops_are_noops():
    counter = SaturatingCounter(10, initial=4)
    assert counter.add(0) == 4
    assert counter.sub(0) == 4
    assert counter.value() == 4
    full = SaturatingCounter(10, initial=10)
    assert full.add(0) == 10
    empty = SaturatingCounter(10)
    assert empty.sub(0) == 0


def test_large_adds_saturate_exactly_at_max():
    counter = SaturatingCounter(1000)
    assert counter.add(10**18) == 1000
    assert counter.value() == 1000
    assert counter.sub(10**18) == 0
    assert counter.add(2**64) == 1000
    assert counter.add(2**64) == 1000


def test_add_sub_roundtrip_without_saturation():
    counter = SaturatingCounter(100, initial=40)
    assert counter.add(25) == 65
    assert counter.sub(25) == 40
    assert counter.value() == 40
    # Landing exactly on MAX is not saturation: the round-trip
    # still returns the original value.
    assert counter.add(60) == 100
    assert counter.sub(60) == 40


def test_saturation_breaks_roundtrip():
    counter = SaturatingCounter(10, initial=10)
    assert counter.add(5) == 10
    assert counter.sub(5) == 5
    assert counter.value() == 5
    # The same loss at the floor: sub past 0 clamps, and the
    # clamped amount does not come back on the next add.
    floor = SaturatingCounter(10, initial=2)
    assert floor.sub(5) == 0
    assert floor.add(5) == 5


def test_negative_amounts_rejected_and_change_nothing():
    counter = SaturatingCounter(10, initial=4)
    with pytest.raises(ContractViolation):
        counter.add(-1)
    with pytest.raises(ContractViolation):
        counter.sub(-3)
    assert counter.value() == 4


def test_constructor_rejects_bad_maximum_and_initial():
    with pytest.raises(ValueError):
        SaturatingCounter(-1)
    with pytest.raises(ValueError):
        SaturatingCounter(10, initial=11)
    with pytest.raises(ValueError):
        SaturatingCounter(10, initial=-1)


def test_maximum_zero_counter_never_moves():
    counter = SaturatingCounter(0)
    assert counter.value() == 0
    assert counter.add(5) == 0
    assert counter.increment() == 0
    assert counter.sub(5) == 0
    assert counter.decrement() == 0


def test_value_peek_does_not_change_anything():
    counter = SaturatingCounter(10, initial=7)
    assert counter.value() == 7
    assert counter.value() == 7
    assert counter.add(1) == 8
    assert counter.value() == 8


def test_property_random_sequences_match_reference_model():
    rng = random.Random(20261221)
    for trial in range(30):
        maximum = rng.choice([0, 1, 5, 10, 100])
        initial = rng.randint(0, maximum)
        counter = SaturatingCounter(maximum, initial=initial)
        reference = ReferenceCounter(maximum, initial=initial)
        for _ in range(200):
            action = rng.random()
            if action < 0.4:
                n = rng.choice([0, 1, 2, 3, 7, maximum, maximum + 1, 10**6])
                assert counter.add(n) == reference.add(n)
            elif action < 0.8:
                n = rng.choice([0, 1, 2, 3, 7, maximum, maximum + 1, 10**6])
                assert counter.sub(n) == reference.sub(n)
            elif action < 0.9:
                assert counter.increment() == reference.increment()
            else:
                assert counter.decrement() == reference.decrement()
            assert counter.value() == reference.value
            assert 0 <= counter.value() <= maximum


class WrappingCounter(SaturatingCounter):
    """A deliberately broken counter: add wraps modulo
    MAX + 1 instead of clamping, like fixed-width overflow."""

    @ensures(lambda self, n, result, old: _add_ok(self, n, result, old))
    def add(self, n):
        self._value = (self._value + n) % (self._maximum + 1)
        return self._value


def test_wrapping_add_is_caught_by_clamp_clause():
    counter = WrappingCounter(10, initial=9)
    # Wrapping gives (9 + 3) % 11 = 1; the clamp clause
    # requires min(9 + 3, 10) = 10.
    with pytest.raises(ContractViolation) as excinfo:
        counter.add(3)
    assert excinfo.value.clause == "ensures"
    assert "add" in excinfo.value.function


def test_saturating_counter_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "saturating_counter.py")
    assert passed, report
    assert report.count("PASS  example_") == 8
