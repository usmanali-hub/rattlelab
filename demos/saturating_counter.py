"""Runtime mirror of projects/saturating-counter.

The Rattle project's contract: the value is always within
[0, MAX], add(n) gives min(old + n, MAX), sub(n) gives
max(old - n, 0), add(0) and sub(0) change nothing, add then
sub of the same amount returns the original value when the add
did not saturate (old + n <= MAX), and incrementing at MAX
stays at MAX — the counter clamps, it never wraps. This module
states the same contract with contractcheck decorators, in
terms of the counter's model (the two clamp functions), and
checks it at run time. Python integers are unbounded, so the
large-add examples use amounts past u64; the Rattle program's
amounts are u64, where negativity is excluded by the type and
stated here as a requires clause instead. Runtime checking
covers the executions tried; the Rattle proof would cover all
inputs.

Run the checker:  python -m contractcheck check demos/saturating_counter.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ContractViolation, ensures, requires


def _sat_add(value, maximum, n):
    """Saturating addition — the contract's model for add."""
    return min(maximum, value + n)


def _sat_sub(value, n):
    """Saturating subtraction — the contract's model for sub."""
    return max(value - n, 0)


def _state(counter):
    return (counter._value, counter._maximum)


def _add_ok(counter, n, result, old):
    expected = _sat_add(old.self._value, old.self._maximum, n)
    return (
        result == expected
        and counter._value == expected
        and 0 <= counter._value <= counter._maximum
        and counter._maximum == old.self._maximum
    )


def _sub_ok(counter, n, result, old):
    expected = _sat_sub(old.self._value, n)
    return (
        result == expected
        and counter._value == expected
        and 0 <= counter._value <= counter._maximum
        and counter._maximum == old.self._maximum
    )


def _increment_ok(counter, result, old):
    # The clamp clause, plus the no-wrap clause stated on its
    # own: a counter already at MAX stays at MAX. A wrapping
    # (modulo) increment would return 0 there and fail here.
    return (
        _add_ok(counter, 1, result, old)
        and (old.self._value != old.self._maximum or result == counter._maximum)
    )


def _decrement_ok(counter, result, old):
    return (
        _sub_ok(counter, 1, result, old)
        and (old.self._value != 0 or result == 0)
    )


class SaturatingCounter:
    """A counter bounded to [0, maximum] that clamps, never wraps.

    maximum: the upper bound MAX, must not be negative. A
        maximum of 0 is degenerate but honest: the counter
        sits at 0 and every operation leaves it there.
    initial: starting value, must already be within
        [0, maximum]; the constructor rejects an out-of-range
        start rather than silently clamping it.
    """

    def __init__(self, maximum, initial=0):
        if maximum < 0:
            raise ValueError("maximum must not be negative")
        if not 0 <= initial <= maximum:
            raise ValueError("initial must be within [0, maximum]")
        self._maximum = maximum
        self._value = initial

    @ensures(
        lambda self, result, old: result == old.self._value
        and 0 <= result <= self._maximum
        and _state(self) == _state(old.self)
    )
    def value(self):
        """The current value, guaranteed in range. Asking never
        changes the counter."""
        return self._value

    @requires(lambda self, n: n >= 0)
    @ensures(lambda self, n, result, old: _add_ok(self, n, result, old))
    def add(self, n):
        """Add n, clamping at MAX: the new value is
        min(old + n, MAX). Returns the new value."""
        self._value = _sat_add(self._value, self._maximum, n)
        return self._value

    @requires(lambda self, n: n >= 0)
    @ensures(lambda self, n, result, old: _sub_ok(self, n, result, old))
    def sub(self, n):
        """Subtract n, clamping at 0: the new value is
        max(old - n, 0). Returns the new value."""
        self._value = _sat_sub(self._value, n)
        return self._value

    @ensures(lambda self, result, old: _increment_ok(self, result, old))
    def increment(self):
        """Add one, clamping at MAX. At MAX this stays at MAX;
        it never wraps to 0."""
        self._value = _sat_add(self._value, self._maximum, 1)
        return self._value

    @ensures(lambda self, result, old: _decrement_ok(self, result, old))
    def decrement(self):
        """Subtract one, clamping at 0. At 0 this stays at 0."""
        self._value = _sat_sub(self._value, 1)
        return self._value

    def maximum(self):
        return self._maximum


def example_clamp_at_max():
    counter = SaturatingCounter(10, initial=8)
    added = counter.add(5)  # 8 + 5 = 13, clamped to 10
    return added == 10 and counter.value() == 10 and counter.add(1) == 10


def example_clamp_at_zero():
    counter = SaturatingCounter(10, initial=3)
    subtracted = counter.sub(7)  # 3 - 7 would be -4, clamped to 0
    return subtracted == 0 and counter.value() == 0 and counter.sub(1) == 0


def example_no_wrap_on_overflow_add():
    counter = SaturatingCounter(255, initial=250)
    overflowed = counter.add(10)  # a wrapping u8 counter gives 4
    incremented = counter.increment()
    return (
        overflowed == 255
        and incremented == 255
        and counter.value() == 255
        and counter.increment() == 255
    )


def example_add_sub_roundtrip_without_saturation():
    counter = SaturatingCounter(100, initial=40)
    # No saturation: 40 + 25 = 65 <= 100, so the round-trip
    # returns the original value.
    after_add = counter.add(25)
    after_sub = counter.sub(25)
    return after_add == 65 and after_sub == 40 and counter.value() == 40


def example_saturation_breaks_roundtrip_honestly():
    counter = SaturatingCounter(10, initial=10)
    # The add saturates (10 + 5 clamps to 10), so the clamped
    # amount is gone and the round-trip does NOT return 10.
    # This is the counterexample the round-trip precondition
    # (old + n <= MAX) excludes.
    after_add = counter.add(5)
    after_sub = counter.sub(5)
    return after_add == 10 and after_sub == 5 and counter.value() == 5


def example_zero_ops_are_noops():
    counter = SaturatingCounter(10, initial=4)
    return (
        counter.add(0) == 4
        and counter.sub(0) == 4
        and counter.value() == 4
    )


def example_large_adds_saturate_exactly_at_max():
    counter = SaturatingCounter(1000)
    huge = counter.add(10**18)
    at_max = counter.value()
    counter.sub(10**18)
    return (
        huge == 1000
        and at_max == 1000
        and counter.value() == 0
        and counter.add(2**64) == 1000
    )


def example_negative_amounts_rejected():
    counter = SaturatingCounter(10, initial=4)
    for operation in (counter.add, counter.sub):
        try:
            operation(-1)
        except ContractViolation:
            continue
        return False
    return counter.value() == 4
