"""Runtime mirror of projects/semaphore.

The Rattle project's contract: a counting semaphore with a
fixed capacity, starting full. `try_acquire` is
non-blocking: it succeeds exactly when a permit is
available, taking one permit; at zero permits it fails and
changes nothing — it never waits and never goes negative.
`try_acquire_n(n)` is the atomic multi-permit form: it
succeeds exactly when at least n permits are available and
takes all n, or fails and takes none; asking for more than
the capacity can never succeed. `release` returns one held
permit; `release_n(n)` returns n. A release is pairing
accounting, not a suggestion: it succeeds exactly when at
least n permits are currently held, and an over-release —
releasing more than is held — is rejected whole, changing
nothing. It is never clamped to capacity and never partly
applied, so permits can never be inflated above capacity by
releasing permits nobody holds. At all times
available + held == capacity, with both counts between 0
and capacity. Lifetime counters keep the pairing honest:
acquired == released + held + forgotten, where `reset`
restores the semaphore to full, returns how many held
permits it forgot, and moves exactly those into the
forgotten count — a pre-reset holder releasing afterwards
is an over-release and is rejected unless permits have been
acquired since. This module states the same contract with
contractcheck decorators, in terms of the semaphore's
model, and checks it at run time. One honest difference:
Python counters are unbounded, while the Rattle program's
are u64, so its operations carry requires clauses that the
lifetime counters do not overflow. Runtime checking covers
the executions tried; the Rattle proof would cover all
inputs.

Run the checker:  python -m contractcheck check demos/semaphore.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ContractViolation, ensures, requires

U64_MAX = 2**64 - 1


def _model(semaphore):
    """The semaphore's model — the contract's vocabulary:
    (available, held, acquired_total, released_total,
    forgotten_total). Held is derived, capacity - available,
    never stored, so it cannot disagree with available.
    Capacity is checked separately and never changes."""
    return (
        semaphore._available,
        semaphore._capacity - semaphore._available,
        semaphore._acquired_total,
        semaphore._released_total,
        semaphore._forgotten_total,
    )


def _well_formed(model, capacity):
    """The invariant every state must satisfy, whatever path
    reached it: permits never negative, never above
    capacity, available + held == capacity, and the pairing
    accounting identity — every permit ever acquired has
    been released, is still held, or was forgotten by a
    reset."""
    available, held, acquired, released, forgotten = model
    return (
        capacity >= 1
        and 0 <= available <= capacity
        and 0 <= held <= capacity
        and available + held == capacity
        and acquired >= 0
        and released >= 0
        and forgotten >= 0
        and acquired == released + held + forgotten
    )


def _acquire_ok(semaphore, n, result, old):
    available, held, acquired, released, forgotten = _model(old.self)
    if available >= n:
        # Non-blocking success: exactly n permits move from
        # available to held, and the lifetime counter says so.
        expected_result = True
        expected = (
            available - n,
            held + n,
            acquired + n,
            released,
            forgotten,
        )
    else:
        # Not enough permits — including n above capacity,
        # which can never succeed. Failure is atomic: no
        # partial take, nothing changes at all.
        expected_result = False
        expected = _model(old.self)
    return (
        result == expected_result
        and _model(semaphore) == expected
        and semaphore._capacity == old.self._capacity
        and _well_formed(_model(semaphore), semaphore._capacity)
    )


def _release_ok(semaphore, n, result, old):
    available, held, acquired, released, forgotten = _model(old.self)
    if held >= n:
        # A paired release: exactly n permits move back from
        # held to available.
        expected_result = True
        expected = (
            available + n,
            held - n,
            acquired,
            released + n,
            forgotten,
        )
    else:
        # Over-release: more permits offered back than are
        # held. Rejected whole and changing nothing — never
        # clamped to capacity, never partly applied. This
        # identity arm is what stops permits being inflated
        # above capacity by releasing permits nobody holds.
        expected_result = False
        expected = _model(old.self)
    return (
        result == expected_result
        and _model(semaphore) == expected
        and semaphore._capacity == old.self._capacity
        and _well_formed(_model(semaphore), semaphore._capacity)
    )


def _reset_ok(semaphore, result, old):
    available, held, acquired, released, forgotten = _model(old.self)
    # Reset restores full availability and forgets every held
    # permit, returning how many it forgot. The acquired and
    # released counters do not move; the forgotten count
    # absorbs the held permits so the accounting identity
    # still balances.
    expected = (
        old.self._capacity,
        0,
        acquired,
        released,
        forgotten + held,
    )
    return (
        result == held
        and _model(semaphore) == expected
        and semaphore._capacity == old.self._capacity
        and _well_formed(_model(semaphore), semaphore._capacity)
    )


class Semaphore:
    """A counting semaphore with a fixed capacity.

    capacity: total permits, at least 1. The semaphore starts
        full: available == capacity, held == 0.
    try_acquire / try_acquire_n(n): non-blocking. Succeed
        exactly when enough permits are available, taking
        them all; otherwise fail and change nothing. They
        never wait, so a caller that wants blocking behaviour
        must retry or wait outside this contract.
    release / release_n(n): return held permits. Succeed
        exactly when at least that many permits are held;
        an over-release is rejected whole, never clamped.
    reset(): restore full availability, forgetting held
        permits; returns how many were forgotten.
    """

    def __init__(self, capacity):
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        self._capacity = capacity
        self._available = capacity
        self._acquired_total = 0
        self._released_total = 0
        self._forgotten_total = 0

    @ensures(lambda self, result, old: _acquire_ok(self, 1, result, old))
    def try_acquire(self):
        """Take one permit if one is available; return True.
        At zero permits return False and change nothing."""
        if self._available >= 1:
            self._available -= 1
            self._acquired_total += 1
            return True
        return False

    @requires(lambda self, n: 1 <= n <= U64_MAX)
    @ensures(lambda self, n, result, old: _acquire_ok(self, n, result, old))
    def try_acquire_n(self, n):
        """Take n permits atomically if at least n are
        available; otherwise take none and return False.
        Asking for more than the capacity never succeeds."""
        if self._available >= n:
            self._available -= n
            self._acquired_total += n
            return True
        return False

    @ensures(lambda self, result, old: _release_ok(self, 1, result, old))
    def release(self):
        """Return one held permit; return True. If no permit
        is held this is an over-release: return False and
        change nothing — permits are never inflated above
        capacity."""
        if self._capacity - self._available >= 1:
            self._available += 1
            self._released_total += 1
            return True
        return False

    @requires(lambda self, n: 1 <= n <= U64_MAX)
    @ensures(lambda self, n, result, old: _release_ok(self, n, result, old))
    def release_n(self, n):
        """Return n held permits atomically if at least n are
        held; otherwise return none of them and return
        False. Over-release is rejected whole, never partly
        applied and never clamped."""
        if self._capacity - self._available >= n:
            self._available += n
            self._released_total += n
            return True
        return False

    @ensures(lambda self, result, old: _reset_ok(self, result, old))
    def reset(self):
        """Restore full availability, forgetting every held
        permit; return how many held permits were forgotten.
        Holders from before the reset no longer hold anything
        this semaphore recognises: their later releases are
        over-releases unless permits are acquired again
        first."""
        forgotten = self._capacity - self._available
        self._available = self._capacity
        self._forgotten_total += forgotten
        return forgotten

    def snapshot(self):
        """The model tuple: (available, held, acquired_total,
        released_total, forgotten_total). Asking changes
        nothing."""
        return _model(self)

    def available(self):
        return self._available

    def held(self):
        return self._capacity - self._available

    def capacity(self):
        return self._capacity


def example_starts_full_and_acquires_to_empty():
    semaphore = Semaphore(3)
    taken = [semaphore.try_acquire() for _ in range(3)]
    return (
        taken == [True, True, True]
        and semaphore.snapshot() == (0, 3, 3, 0, 0)
        and semaphore.available() + semaphore.held() == 3
    )


def example_acquire_at_zero_fails_and_changes_nothing():
    semaphore = Semaphore(2)
    semaphore.try_acquire()
    semaphore.try_acquire()
    before = semaphore.snapshot()
    # Non-blocking: at zero permits the acquire fails at
    # once, goes no lower, and changes nothing.
    failed = semaphore.try_acquire()
    return failed is False and semaphore.snapshot() == before


def example_release_pairs_with_acquire():
    semaphore = Semaphore(1)
    semaphore.try_acquire()
    blocked = semaphore.try_acquire()
    released = semaphore.release()
    # The released permit is the one the next acquire takes.
    retaken = semaphore.try_acquire()
    return (
        blocked is False
        and released is True
        and retaken is True
        and semaphore.snapshot() == (0, 1, 2, 1, 0)
    )


def example_over_release_rejected_not_clamped():
    semaphore = Semaphore(2)
    semaphore.try_acquire()
    # One permit held, two offered back: rejected whole, not
    # clamped to the one that would fit.
    rejected = semaphore.release_n(2)
    after_reject = semaphore.snapshot()
    semaphore.release()
    # Now full with nothing held: a further release is an
    # over-release and must not inflate permits above 2.
    inflated = semaphore.release()
    return (
        rejected is False
        and after_reject == (1, 1, 1, 0, 0)
        and inflated is False
        and semaphore.snapshot() == (2, 0, 1, 1, 0)
    )


def example_multi_permit_acquire_is_atomic():
    semaphore = Semaphore(4)
    semaphore.try_acquire_n(3)
    before = semaphore.snapshot()
    # One permit available, two asked for: none are taken.
    failed = semaphore.try_acquire_n(2)
    unchanged = semaphore.snapshot() == before
    exact = semaphore.try_acquire_n(1)
    return (
        failed is False
        and unchanged
        and exact is True
        and semaphore.snapshot() == (0, 4, 4, 0, 0)
    )


def example_acquire_above_capacity_never_succeeds():
    semaphore = Semaphore(3)
    # Full, and still five permits can never be taken from a
    # capacity of three.
    failed = semaphore.try_acquire_n(5)
    return failed is False and semaphore.snapshot() == (3, 0, 0, 0, 0)


def example_reset_forgets_held_and_balances_accounts():
    semaphore = Semaphore(3)
    semaphore.try_acquire_n(2)
    semaphore.release()
    forgotten = semaphore.reset()
    # One permit was held at the reset; the pre-reset holder
    # releasing now is an over-release, and the accounts
    # balance: acquired 2 == released 1 + held 0 + forgotten 1.
    stale_release = semaphore.release()
    return (
        forgotten == 1
        and stale_release is False
        and semaphore.snapshot() == (3, 0, 2, 1, 1)
    )


def example_invalid_counts_rejected_and_change_nothing():
    semaphore = Semaphore(2)
    semaphore.try_acquire()
    before = semaphore.snapshot()
    for operation in (
        lambda: semaphore.try_acquire_n(0),
        lambda: semaphore.try_acquire_n(-1),
        lambda: semaphore.release_n(0),
        lambda: semaphore.release_n(-3),
    ):
        try:
            operation()
        except ContractViolation:
            continue
        return False
    return semaphore.snapshot() == before
