"""Tests for the semaphore runtime mirror
(demos/semaphore.py)."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from semaphore import Semaphore, _acquire_ok, _release_ok


def test_starts_full():
    semaphore = Semaphore(4)
    assert semaphore.snapshot() == (4, 0, 0, 0, 0)
    assert semaphore.available() == 4
    assert semaphore.held() == 0
    assert semaphore.capacity() == 4


def test_capacity_must_be_positive():
    with pytest.raises(ValueError):
        Semaphore(0)
    with pytest.raises(ValueError):
        Semaphore(-2)


def test_acquire_until_empty_then_fails():
    semaphore = Semaphore(3)
    assert [semaphore.try_acquire() for _ in range(3)] == [True] * 3
    assert semaphore.snapshot() == (0, 3, 3, 0, 0)
    assert semaphore.try_acquire() is False
    assert semaphore.snapshot() == (0, 3, 3, 0, 0)


def test_capacity_one_edge():
    semaphore = Semaphore(1)
    assert semaphore.try_acquire() is True
    assert semaphore.try_acquire() is False
    assert semaphore.release() is True
    assert semaphore.release() is False
    assert semaphore.snapshot() == (1, 0, 1, 1, 0)


def test_failed_acquire_changes_nothing():
    semaphore = Semaphore(2)
    semaphore.try_acquire_n(2)
    before = semaphore.snapshot()
    for _ in range(10):
        assert semaphore.try_acquire() is False
        assert semaphore.try_acquire_n(2) is False
    assert semaphore.snapshot() == before


def test_release_returns_permit_for_reacquire():
    semaphore = Semaphore(2)
    semaphore.try_acquire_n(2)
    assert semaphore.try_acquire() is False
    assert semaphore.release() is True
    assert semaphore.try_acquire() is True
    assert semaphore.snapshot() == (0, 2, 3, 1, 0)


def test_over_release_rejected_not_clamped():
    semaphore = Semaphore(3)
    # Nothing held: releasing into a full semaphore must not
    # inflate permits above capacity.
    assert semaphore.release() is False
    assert semaphore.release_n(3) is False
    assert semaphore.snapshot() == (3, 0, 0, 0, 0)
    semaphore.try_acquire()
    # One held, two offered: rejected whole, not clamped to
    # the one release that would fit, not partly applied.
    assert semaphore.release_n(2) is False
    assert semaphore.snapshot() == (2, 1, 1, 0, 0)


def test_multi_permit_acquire_atomic():
    semaphore = Semaphore(5)
    assert semaphore.try_acquire_n(5) is True
    assert semaphore.release_n(2) is True
    # Two available, three asked: none taken.
    assert semaphore.try_acquire_n(3) is False
    assert semaphore.snapshot() == (2, 3, 5, 2, 0)
    assert semaphore.try_acquire_n(2) is True
    assert semaphore.snapshot() == (0, 5, 7, 2, 0)


def test_acquire_above_capacity_never_succeeds():
    semaphore = Semaphore(3)
    assert semaphore.try_acquire_n(4) is False
    assert semaphore.try_acquire_n(100) is False
    assert semaphore.snapshot() == (3, 0, 0, 0, 0)
    # Even after a reset to full, capacity is still the cap.
    semaphore.try_acquire_n(3)
    semaphore.reset()
    assert semaphore.try_acquire_n(4) is False


def test_release_n_atomic_and_paired():
    semaphore = Semaphore(4)
    semaphore.try_acquire_n(3)
    assert semaphore.release_n(3) is True
    assert semaphore.snapshot() == (4, 0, 3, 3, 0)
    # The same three permits cannot be released twice.
    assert semaphore.release_n(3) is False
    assert semaphore.snapshot() == (4, 0, 3, 3, 0)


def test_reset_restores_full_and_returns_forgotten():
    semaphore = Semaphore(3)
    semaphore.try_acquire_n(2)
    assert semaphore.reset() == 2
    assert semaphore.snapshot() == (3, 0, 2, 0, 2)
    # Resetting a full semaphore forgets nothing.
    assert semaphore.reset() == 0
    assert semaphore.snapshot() == (3, 0, 2, 0, 2)


def test_release_after_reset_is_over_release():
    semaphore = Semaphore(2)
    semaphore.try_acquire()
    semaphore.reset()
    # The pre-reset holder's release pairs with nothing now.
    assert semaphore.release() is False
    assert semaphore.snapshot() == (2, 0, 1, 0, 1)
    # But permits acquired after the reset pair normally.
    assert semaphore.try_acquire() is True
    assert semaphore.release() is True
    assert semaphore.snapshot() == (2, 0, 2, 1, 1)


def test_accounting_identity_across_mixed_operations():
    semaphore = Semaphore(4)
    semaphore.try_acquire_n(3)
    semaphore.release()
    semaphore.try_acquire_n(2)
    semaphore.reset()
    semaphore.try_acquire()
    available, held, acquired, released, forgotten = semaphore.snapshot()
    assert available + held == 4
    assert acquired == released + held + forgotten
    assert (available, held, acquired, released, forgotten) == (3, 1, 6, 1, 4)


def test_invalid_counts_rejected_and_change_nothing():
    semaphore = Semaphore(2)
    semaphore.try_acquire()
    before = semaphore.snapshot()
    with pytest.raises(ContractViolation):
        semaphore.try_acquire_n(0)
    with pytest.raises(ContractViolation):
        semaphore.try_acquire_n(-1)
    with pytest.raises(ContractViolation):
        semaphore.release_n(0)
    with pytest.raises(ContractViolation):
        semaphore.release_n(-5)
    assert semaphore.snapshot() == before


def test_queries_change_nothing():
    semaphore = Semaphore(3)
    semaphore.try_acquire()
    before = semaphore.snapshot()
    assert semaphore.available() == 2
    assert semaphore.held() == 1
    assert semaphore.capacity() == 3
    assert semaphore.snapshot() == before


class ReferenceSemaphore:
    """Independent oracle: the contract as plain arithmetic
    over a dict, written from the plain-English clauses. No
    shared code with the demo: held is recomputed from the
    dict's available count, and every operation is decided
    by comparing against the dict, not object fields."""

    def __init__(self, capacity):
        self.capacity = capacity
        self.s = {
            "available": capacity,
            "acquired": 0,
            "released": 0,
            "forgotten": 0,
        }

    def held(self):
        return self.capacity - self.s["available"]

    def snapshot(self):
        s = self.s
        return (
            s["available"],
            self.held(),
            s["acquired"],
            s["released"],
            s["forgotten"],
        )

    def acquire(self, n):
        if self.s["available"] >= n:
            self.s["available"] -= n
            self.s["acquired"] += n
            return True
        return False

    def release(self, n):
        if self.held() >= n:
            self.s["available"] += n
            self.s["released"] += n
            return True
        return False

    def reset(self):
        forgotten = self.held()
        self.s["available"] = self.capacity
        self.s["forgotten"] += forgotten
        return forgotten


def test_property_random_sequences_match_oracle():
    rng = random.Random(20261225)
    operations = 0
    acquire_ok = acquire_failed = 0
    release_ok = over_releases = 0
    resets = forgotten_total = 0
    for _trial in range(200):
        capacity = rng.choice([1, 2, 3, 4, 6])
        semaphore = Semaphore(capacity)
        oracle = ReferenceSemaphore(capacity)
        for _ in range(100):
            operations += 1
            roll = rng.random()
            # Counts run past capacity on purpose, so
            # never-succeeds acquires and over-releases are
            # exercised, not just the happy path.
            n = rng.randrange(1, capacity + 3)
            if roll < 0.35:
                result = semaphore.try_acquire()
                assert result == oracle.acquire(1)
                acquire_ok += result
                acquire_failed += not result
            elif roll < 0.55:
                result = semaphore.try_acquire_n(n)
                assert result == oracle.acquire(n)
                acquire_ok += result
                acquire_failed += not result
            elif roll < 0.75:
                result = semaphore.release()
                assert result == oracle.release(1)
                release_ok += result
                over_releases += not result
            elif roll < 0.95:
                result = semaphore.release_n(n)
                assert result == oracle.release(n)
                release_ok += result
                over_releases += not result
            else:
                result = semaphore.reset()
                assert result == oracle.reset()
                resets += 1
                forgotten_total += result
            snapshot = semaphore.snapshot()
            assert snapshot == oracle.snapshot()
            available, held, acquired, released, forgotten = snapshot
            # The invariant, after every single operation.
            assert 0 <= available <= capacity
            assert 0 <= held <= capacity
            assert available + held == capacity
            assert acquired == released + held + forgotten
    assert operations == 20_000
    # The random walk really exercised every arm: successes,
    # failed acquires, over-releases, and resets that forgot
    # held permits.
    assert acquire_ok > 1_000
    assert acquire_failed > 1_000
    assert release_ok > 1_000
    assert over_releases > 1_000
    assert resets > 100
    assert forgotten_total > 100


class OverReleasingSemaphore(Semaphore):
    """A deliberately broken semaphore: release always
    succeeds and adds a permit, so releasing permits nobody
    holds inflates availability above capacity — the classic
    semaphore bug that lets more holders in than the
    capacity allows. Everything else is kept correct so the
    release clause is the one that has to catch it."""

    @ensures(lambda self, result, old: _release_ok(self, 1, result, old))
    def release(self):
        self._available += 1
        self._released_total += 1
        return True


def test_over_release_inflation_caught_by_release_clause():
    semaphore = OverReleasingSemaphore(2)
    semaphore.try_acquire()
    # One paired release is fine; the second releases a
    # permit nobody holds and would push available to 3.
    assert semaphore.release() is True
    with pytest.raises(ContractViolation) as excinfo:
        semaphore.release()
    assert excinfo.value.clause == "ensures"
    assert "release" in excinfo.value.function


class NegativeAcquireSemaphore(Semaphore):
    """A deliberately broken semaphore: try_acquire always
    succeeds and decrements, so acquiring at zero permits
    drives availability negative and admits a holder the
    capacity has no permit for."""

    @ensures(lambda self, result, old: _acquire_ok(self, 1, result, old))
    def try_acquire(self):
        self._available -= 1
        self._acquired_total += 1
        return True


def test_acquire_at_zero_going_negative_caught_by_acquire_clause():
    semaphore = NegativeAcquireSemaphore(1)
    assert semaphore.try_acquire() is True
    # No permits left: the clause requires failure with
    # nothing changed, not a second holder at available -1.
    with pytest.raises(ContractViolation) as excinfo:
        semaphore.try_acquire()
    assert excinfo.value.clause == "ensures"
    assert "try_acquire" in excinfo.value.function


def test_semaphore_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "semaphore.py")
    assert passed, report
    assert report.count("PASS  example_") == 8
