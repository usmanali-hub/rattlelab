"""Tests for the token-bucket runtime mirror (demos/token_bucket.py)."""

import random
import sys
from fractions import Fraction
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from token_bucket import FakeClock, TokenBucket, _acquire_ok, _available


class ReferenceBucket:
    """Independent reference model: the contract in ten lines.

    Available = min(capacity, stored + rate * elapsed); a
    successful acquire commits the refill and deducts exactly n;
    a failed acquire commits nothing.
    """

    def __init__(self, capacity, rate):
        self.capacity = Fraction(capacity)
        self.rate = Fraction(rate)
        self.stored = self.capacity
        self.last = Fraction(0)

    def available(self, now):
        return min(self.capacity, self.stored + self.rate * (now - self.last))

    def try_acquire(self, n, now):
        level = self.available(now)
        if level < n:
            return False
        self.stored = level - n
        self.last = now
        return True

    def refill(self, now):
        self.stored = self.available(now)
        self.last = now
        return self.stored


def test_starts_full_and_deducts_exactly():
    bucket = TokenBucket(5, 1, clock=FakeClock())
    assert bucket.tokens() == 5
    assert bucket.try_acquire(2) is True
    assert bucket.tokens() == 3
    assert bucket.try_acquire() is True
    assert bucket.tokens() == 2


def test_acquire_exactly_all_tokens():
    bucket = TokenBucket(4, 1, clock=FakeClock())
    assert bucket.try_acquire(4) is True
    assert bucket.tokens() == 0
    assert bucket.try_acquire(1) is False
    assert bucket.tokens() == 0


def test_acquire_more_than_capacity_always_fails():
    clock = FakeClock()
    bucket = TokenBucket(3, 10, clock=clock)
    assert bucket.try_acquire(4) is False
    clock.advance(1000)
    assert bucket.try_acquire(4) is False
    assert bucket.tokens() == 3


def test_failed_acquire_changes_nothing_and_loses_no_time():
    clock = FakeClock()
    bucket = TokenBucket(3, 1, clock=clock)
    bucket.try_acquire(2)
    clock.advance(1)
    assert bucket.tokens() == 2
    assert bucket.try_acquire(3) is False
    assert bucket.tokens() == 2
    clock.advance(1)
    assert bucket.try_acquire(3) is True
    assert bucket.tokens() == 0


def test_refill_is_proportional_and_capped_at_capacity():
    clock = FakeClock()
    bucket = TokenBucket(10, 2, clock=clock)
    bucket.try_acquire(10)
    clock.advance(2)
    assert bucket.tokens() == 4
    assert bucket.refill() == 4
    clock.advance(1)
    assert bucket.tokens() == 6
    clock.advance(100)
    assert bucket.tokens() == 10
    assert bucket.refill() == 10


def test_fractional_rate_and_subsecond_clock_are_exact():
    clock = FakeClock()
    bucket = TokenBucket(2, Fraction(1, 3), clock=clock)
    bucket.try_acquire(2)
    clock.advance(Fraction(3, 2))
    assert bucket.tokens() == Fraction(1, 2)
    assert bucket.try_acquire(Fraction(1, 2)) is True
    assert bucket.tokens() == 0


def test_zero_and_negative_acquire_rejected():
    bucket = TokenBucket(5, 1, clock=FakeClock())
    with pytest.raises(ContractViolation):
        bucket.try_acquire(0)
    with pytest.raises(ContractViolation):
        bucket.try_acquire(-2)
    assert bucket.tokens() == 5


def test_backwards_clock_rejected_by_every_operation():
    clock = FakeClock(10)
    bucket = TokenBucket(5, 1, clock=clock)
    bucket.try_acquire(1)
    clock.set(9)
    with pytest.raises(ContractViolation):
        bucket.try_acquire(1)
    with pytest.raises(ContractViolation):
        bucket.refill()
    with pytest.raises(ContractViolation):
        bucket.tokens()
    clock.set(10)
    assert bucket.tokens() == 4


def test_zero_refill_rate_never_refills():
    clock = FakeClock()
    bucket = TokenBucket(2, 0, clock=clock)
    bucket.try_acquire(2)
    clock.advance(3600)
    assert bucket.tokens() == 0
    assert bucket.try_acquire(1) is False


def test_constructor_rejects_bad_capacity_and_rate():
    with pytest.raises(ValueError):
        TokenBucket(0, 1, clock=FakeClock())
    with pytest.raises(ValueError):
        TokenBucket(-1, 1, clock=FakeClock())
    with pytest.raises(ValueError):
        TokenBucket(5, -1, clock=FakeClock())


def test_tokens_peek_does_not_commit_refill():
    clock = FakeClock()
    bucket = TokenBucket(5, 1, clock=clock)
    bucket.try_acquire(5)
    clock.advance(2)
    assert bucket.tokens() == 2
    assert bucket.tokens() == 2
    clock.advance(1)
    assert bucket.try_acquire(3) is True
    assert bucket.tokens() == 0


def test_property_random_sequences_match_reference_model():
    rng = random.Random(20261220)
    for trial in range(30):
        capacity = rng.choice([1, 3, 5, 10])
        rate = rng.choice([Fraction(0), Fraction(1, 2), Fraction(1), Fraction(3, 2), Fraction(5)])
        clock = FakeClock()
        bucket = TokenBucket(capacity, rate, clock=clock)
        reference = ReferenceBucket(capacity, rate)
        for _ in range(200):
            clock.advance(rng.choice([0, Fraction(1, 4), Fraction(1, 2), 1, 3, 7]))
            now = clock()
            action = rng.random()
            if action < 0.6:
                n = rng.choice([Fraction(1, 2), 1, 2, 3, capacity, capacity + 1])
                assert bucket.try_acquire(n) == reference.try_acquire(Fraction(n), now)
            elif action < 0.8:
                assert bucket.refill() == reference.refill(now)
            assert bucket.tokens() == reference.available(now)
            assert 0 <= bucket.tokens() <= capacity


class PartialDeductBucket(TokenBucket):
    """A deliberately broken limiter: a failed acquire still
    deducts whatever tokens were available."""

    @ensures(lambda self, n, result, old: _acquire_ok(self, n, result, old))
    def try_acquire(self, n=1):
        now = self._clock()
        self._op_now = now
        level = _available(self, now)
        if level < n:
            self._tokens = level - level  # steals the partial tokens
            self._last = now
            return False
        self._tokens = level - n
        self._last = now
        return True


def test_partial_deduction_on_failure_is_caught_by_contract():
    bucket = PartialDeductBucket(3, 1, clock=FakeClock())
    bucket.try_acquire(2)
    with pytest.raises(ContractViolation) as excinfo:
        bucket.try_acquire(3)
    assert excinfo.value.clause == "ensures"
    assert "try_acquire" in excinfo.value.function


def test_token_bucket_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "token_bucket.py")
    assert passed, report
    assert report.count("PASS  example_") == 7
