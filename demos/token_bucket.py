"""Runtime mirror of projects/token-bucket.

The Rattle project's contract: tokens never negative and never
above capacity, refill adds rate * elapsed tokens capped at
capacity, try_acquire(n) succeeds if and only if at least n
tokens are available and then deducts exactly n, a failed
acquire changes nothing, and time never goes backwards. This
module states the same contract with contractcheck decorators,
in terms of the bucket's model (the available token count at a
given time), and checks it at run time. The clock is injectable
so tests are deterministic; FakeClock below is the test clock.
Arithmetic is exact (fractions.Fraction), so fractional rates
and sub-second clocks check without rounding slack. Runtime
checking covers the executions tried; the Rattle proof would
cover all inputs.

Run the checker:  python -m contractcheck check demos/token_bucket.py
"""

import sys
import time
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ContractViolation, ensures, requires


def _frac(value):
    """Exact rational for ints, floats (via their decimal text),
    and Fractions."""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, float):
        return Fraction(str(value))
    return Fraction(value)


class FakeClock:
    """A deterministic clock: time moves only when told to."""

    def __init__(self, start=0):
        self._now = _frac(start)

    def __call__(self):
        return self._now

    def advance(self, seconds):
        self._now += _frac(seconds)
        return self._now

    def set(self, when):
        self._now = _frac(when)
        return self._now


def _available(bucket, now):
    """Tokens available at `now` — the contract's model."""
    elapsed = now - bucket._last
    return min(bucket._capacity, bucket._tokens + bucket._rate * elapsed)


def _state(bucket):
    return (bucket._tokens, bucket._last, bucket._capacity, bucket._rate)


def _monotonic(bucket):
    """The clock has not gone backwards since the last refill."""
    return _frac(bucket._clock()) >= bucket._last


def _acquire_ok(bucket, n, result, old):
    # bucket._op_now is the timestamp the operation itself read,
    # so the clause checks the operation that ran, not a later
    # clock reading.
    now = bucket._op_now
    available = _available(old.self, now)
    if result is True:
        return (
            available >= n
            and bucket._tokens == available - n
            and bucket._last == now
            and 0 <= bucket._tokens <= bucket._capacity
        )
    return (
        result is False
        and available < n
        and _state(bucket) == _state(old.self)
    )


def _refill_ok(bucket, result, old):
    now = bucket._op_now
    expected = _available(old.self, now)
    return (
        result == expected
        and bucket._tokens == expected
        and bucket._last == now
        and old.self._tokens <= result <= bucket._capacity
    )


class TokenBucket:
    """A token-bucket rate limiter. Starts full.

    capacity: maximum tokens (burst size), must be positive.
    refill_rate: tokens per second, must not be negative.
    clock: callable returning the current time in seconds;
        defaults to time.monotonic. Must never go backwards —
        the contracts reject a backwards clock.
    """

    def __init__(self, capacity, refill_rate, clock=time.monotonic):
        capacity = _frac(capacity)
        refill_rate = _frac(refill_rate)
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        if refill_rate < 0:
            raise ValueError("refill_rate must not be negative")
        self._capacity = capacity
        self._rate = refill_rate
        self._clock = clock
        self._tokens = capacity
        self._last = _frac(clock())
        self._op_now = self._last

    @requires(lambda self: _monotonic(self))
    @ensures(
        lambda self, result, old: result == _available(old.self, self._op_now)
        and old.self._tokens <= result <= self._capacity
        and _state(self) == _state(old.self)
    )
    def tokens(self):
        """Tokens available now. Asking never changes the bucket."""
        self._op_now = _frac(self._clock())
        return _available(self, self._op_now)

    @requires(lambda self: _monotonic(self))
    @ensures(lambda self, result, old: _refill_ok(self, result, old))
    def refill(self):
        """Commit the refill: stored count becomes the available
        count, and the refill clock restarts now."""
        now = _frac(self._clock())
        self._op_now = now
        self._tokens = _available(self, now)
        self._last = now
        return self._tokens

    @requires(lambda self, n: n > 0)
    @requires(lambda self, n: _monotonic(self))
    @ensures(lambda self, n, result, old: _acquire_ok(self, _frac(n), result, old))
    def try_acquire(self, n=1):
        """Take n tokens if at least n are available.

        Success commits the refill and deducts exactly n.
        Failure changes nothing: the stored count and the refill
        clock are exactly as they were, so elapsed time is not
        lost or double counted.
        """
        n = _frac(n)
        now = _frac(self._clock())
        self._op_now = now
        level = _available(self, now)
        if level < n:
            return False
        self._tokens = level - n
        self._last = now
        return True

    def capacity(self):
        return self._capacity

    def refill_rate(self):
        return self._rate


def example_starts_full_and_acquires():
    clock = FakeClock()
    bucket = TokenBucket(5, 1, clock=clock)
    return (
        bucket.tokens() == 5
        and bucket.try_acquire(2) is True
        and bucket.tokens() == 3
    )


def example_acquire_exactly_all_tokens():
    clock = FakeClock()
    bucket = TokenBucket(4, 1, clock=clock)
    drained = bucket.try_acquire(4)
    return drained is True and bucket.tokens() == 0 and bucket.try_acquire(1) is False


def example_failed_acquire_changes_nothing():
    clock = FakeClock()
    bucket = TokenBucket(3, 1, clock=clock)
    bucket.try_acquire(2)
    clock.advance(1)  # one token refills; 2 available
    rejected = bucket.try_acquire(3)
    # The failure deducted nothing and lost no time: the refilled
    # token is still there, and one more second completes the 3.
    clock.advance(1)
    return rejected is False and bucket.try_acquire(3) is True and bucket.tokens() == 0


def example_refill_is_proportional_and_capped():
    clock = FakeClock()
    bucket = TokenBucket(10, 2, clock=clock)
    bucket.try_acquire(10)
    clock.advance(2)  # 2 tokens/sec * 2 sec = 4
    after_two = bucket.tokens()
    clock.advance(100)  # would be 204 without the cap
    return after_two == 4 and bucket.tokens() == 10 and bucket.refill() == 10


def example_zero_or_negative_acquire_rejected():
    bucket = TokenBucket(5, 1, clock=FakeClock())
    for bad in (0, -1):
        try:
            bucket.try_acquire(bad)
        except ContractViolation:
            continue
        return False
    return bucket.tokens() == 5


def example_backwards_clock_rejected():
    clock = FakeClock(10)
    bucket = TokenBucket(5, 1, clock=clock)
    bucket.try_acquire(1)
    clock.set(5)  # time goes backwards: the contract refuses
    try:
        bucket.try_acquire(1)
    except ContractViolation:
        return True
    return False


def example_burst_then_recovery_matches_reference():
    clock = FakeClock()
    bucket = TokenBucket(6, Fraction(1, 2), clock=clock)
    # Reference model: available = min(cap, stored + rate*elapsed),
    # commit only on success. Tracked by hand here.
    stored, last = Fraction(6), Fraction(0)

    def reference_acquire(n):
        nonlocal stored, last
        now = clock()
        available = min(Fraction(6), stored + Fraction(1, 2) * (now - last))
        if available < n:
            return False
        stored, last = available - n, now
        return True

    script = [(0, 6), (0, 1), (4, 2), (1, 1), (10, 6), (3, 2), (0, 1)]
    for wait, n in script:
        clock.advance(wait)
        if bucket.try_acquire(n) != reference_acquire(n):
            return False
        now = clock()
        if bucket.tokens() != min(Fraction(6), stored + Fraction(1, 2) * (now - last)):
            return False
    return True
