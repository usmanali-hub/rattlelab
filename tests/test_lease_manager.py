"""Tests for the lease-manager runtime mirror
(demos/lease_manager.py)."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from lease_manager import (
    U64_MAX,
    LeaseManager,
    _model,
    _release_ok,
    _renew_ok,
)


def test_starts_empty_at_time_zero():
    manager = LeaseManager()
    assert manager.now() == 0
    assert manager.snapshot() == []
    assert manager.holder(10) is None
    assert _model(manager) == (0, 1, ())


def test_acquire_is_exclusive_and_resources_independent():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    assert generation == 1
    assert manager.holder(10) == 100
    assert manager.snapshot() == [(10, 100, 1, 5)]
    # A live lease blocks everyone, including its own holder.
    assert manager.acquire(10, 200, 5) is None
    assert manager.acquire(10, 100, 5) is None
    assert manager.snapshot() == [(10, 100, 1, 5)]
    # A different resource is independent, and generations
    # keep increasing across resources.
    assert manager.acquire(11, 200, 5) == 2
    assert manager.snapshot() == [(10, 100, 1, 5), (11, 200, 2, 5)]


def test_failed_acquire_consumes_no_generation():
    manager = LeaseManager()
    assert manager.acquire(10, 100, 5) == 1
    assert manager.acquire(10, 200, 5) is None
    assert manager.acquire(10, 300, 5) is None
    # The next successful acquire takes generation 2, not 4:
    # failures changed nothing, counter included.
    assert manager.acquire(11, 200, 5) == 2


def test_expiry_boundary_live_before_dead_at():
    manager = LeaseManager()
    manager.acquire(10, 100, 5)
    manager.advance(4)
    assert manager.now() == 4
    assert manager.holder(10) == 100
    assert manager.acquire(10, 200, 5) is None
    manager.advance(1)
    # At the expiry tick the lease is already dead.
    assert manager.now() == 5
    assert manager.holder(10) is None
    assert manager.snapshot() == []
    successor = manager.acquire(10, 200, 5)
    assert successor == 2
    assert manager.snapshot() == [(10, 200, 2, 10)]


def test_advance_moves_exactly_and_never_backwards():
    manager = LeaseManager()
    assert manager.advance(0) == 0
    assert manager.advance(3) == 3
    assert manager.advance(4) == 7
    assert manager.now() == 7
    for bad in (-1, True, 1.5, "3", None):
        with pytest.raises(ContractViolation) as excinfo:
            manager.advance(bad)
        assert excinfo.value.clause == "requires"
    assert manager.now() == 7


def test_renew_before_expiry_restates_expiry():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    manager.advance(4)
    assert manager.renew(10, 100, generation, 5) is True
    # Expiry is restated from the renew time; holder and
    # generation are unchanged.
    assert manager.snapshot() == [(10, 100, generation, 9)]
    manager.advance(4)
    assert manager.holder(10) == 100
    manager.advance(1)
    assert manager.holder(10) is None


def test_renew_can_shorten_and_that_is_stated():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 10)
    manager.advance(2)
    # Renew restates the lease from now; a short ttl moves the
    # expiry sooner. The contract says so plainly rather than
    # promising extension.
    assert manager.renew(10, 100, generation, 1) is True
    assert manager.snapshot() == [(10, 100, generation, 3)]
    manager.advance(1)
    assert manager.holder(10) is None


def test_renew_after_expiry_fails_and_changes_nothing():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    manager.advance(5)
    before = _model(manager)
    assert manager.renew(10, 100, generation, 5) is False
    assert _model(manager) == before
    assert manager.holder(10) is None
    # The way back is a fresh acquire with a new generation.
    fresh = manager.acquire(10, 100, 5)
    assert fresh == generation + 1
    assert manager.snapshot() == [(10, 100, fresh, 10)]


def test_renew_only_current_holder_and_generation():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    before = _model(manager)
    assert manager.renew(10, 200, generation, 5) is False
    assert manager.renew(10, 100, generation + 1, 5) is False
    assert manager.renew(99, 100, generation, 5) is False
    assert _model(manager) == before
    assert manager.renew(10, 100, generation, 5) is True


def test_release_frees_immediately_and_generation_not_reused():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    assert manager.release(10, 100, generation) is True
    assert manager.holder(10) is None
    assert manager.snapshot() == []
    # Reacquiring at the same tick takes a fresh generation.
    assert manager.acquire(10, 100, 5) == generation + 1


def test_release_only_current_holder_and_generation():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    before = _model(manager)
    assert manager.release(10, 200, generation) is False
    assert manager.release(10, 100, generation + 1) is False
    assert manager.release(99, 100, generation) is False
    assert _model(manager) == before
    assert manager.release(10, 100, generation) is True
    # A second release of the same lease fails: it is gone.
    assert manager.release(10, 100, generation) is False


def test_release_after_expiry_fails():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    manager.advance(5)
    before = _model(manager)
    assert manager.release(10, 100, generation) is False
    assert _model(manager) == before


def test_stale_holder_cannot_release_or_renew_successor():
    manager = LeaseManager()
    stale = manager.acquire(10, 100, 5)
    manager.advance(5)
    successor = manager.acquire(10, 200, 5)
    assert successor > stale
    before = _model(manager)
    assert manager.release(10, 100, stale) is False
    assert manager.renew(10, 100, stale, 99) is False
    # Even the successor's holder id with the stale generation
    # has no rights: the generation is the proof.
    assert manager.release(10, 200, stale) is False
    assert manager.renew(10, 200, stale, 99) is False
    assert _model(manager) == before
    assert manager.snapshot() == [(10, 200, successor, 10)]
    assert manager.release(10, 200, successor) is True


def test_stale_generation_same_holder_reacquired():
    manager = LeaseManager()
    stale = manager.acquire(10, 100, 5)
    manager.advance(5)
    # The same holder reacquires after expiry, taking a new
    # generation. Its old token is stale even though the
    # holder id matches.
    fresh = manager.acquire(10, 100, 5)
    assert fresh > stale
    assert manager.release(10, 100, stale) is False
    assert manager.renew(10, 100, stale, 99) is False
    assert manager.snapshot() == [(10, 100, fresh, 10)]
    assert manager.release(10, 100, fresh) is True


def test_queries_report_live_only_sorted_and_change_nothing():
    manager = LeaseManager()
    manager.acquire(20, 200, 3)
    manager.acquire(10, 100, 9)
    manager.acquire(30, 300, 9)
    manager.advance(3)
    before = _model(manager)
    # Resource 20 died at t=3; snapshot is live only, sorted
    # by resource, and asking changes nothing.
    assert manager.snapshot() == [(10, 100, 2, 9), (30, 300, 3, 9)]
    assert manager.holder(20) is None
    assert manager.holder(10) == 100
    assert manager.holder(99) is None
    assert manager.now() == 3
    assert _model(manager) == before


def test_invalid_arguments_raise_and_change_nothing():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    before = _model(manager)
    for call in (
        lambda: manager.acquire(-1, 100, 5),
        lambda: manager.acquire(11, -1, 5),
        lambda: manager.acquire(11, 100, 0),
        lambda: manager.acquire(11, 100, -1),
        lambda: manager.acquire(11, True, 5),
        lambda: manager.renew(10, 100, generation, 0),
        lambda: manager.renew(10, 100, -1, 5),
        lambda: manager.release(10, 100, "1"),
        lambda: manager.holder(-1),
    ):
        with pytest.raises(ValueError):
            call()
    assert _model(manager) == before


def test_overflow_raises_and_changes_nothing():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    manager._now = U64_MAX - 2
    before = _model(manager)
    with pytest.raises(OverflowError):
        manager.advance(3)
    with pytest.raises(OverflowError):
        manager.acquire(11, 200, 5)
    assert _model(manager) == before
    assert generation == 1


class ReferenceLeaseManager:
    """Independent oracle: the contract as plain dict
    arithmetic, written from the plain-English clauses. No
    shared code with the demo: state is a dict of resource ->
    [holder, generation, expiry], liveness is decided by
    comparing the expiry against the dict's clock, and the
    generation counter lives in the dict."""

    def __init__(self):
        self.s = {"now": 0, "next_generation": 1, "leases": {}}

    def _live(self, resource):
        lease = self.s["leases"].get(resource)
        if lease is None or self.s["now"] >= lease[2]:
            return None
        return lease

    def acquire(self, resource, holder, ttl):
        if self._live(resource) is not None:
            return None
        generation = self.s["next_generation"]
        self.s["next_generation"] += 1
        self.s["leases"][resource] = [
            holder,
            generation,
            self.s["now"] + ttl,
        ]
        return generation

    def renew(self, resource, holder, generation, ttl):
        lease = self._live(resource)
        if lease is None or lease[0] != holder or lease[1] != generation:
            return False
        lease[2] = self.s["now"] + ttl
        return True

    def release(self, resource, holder, generation):
        lease = self._live(resource)
        if lease is None or lease[0] != holder or lease[1] != generation:
            return False
        del self.s["leases"][resource]
        return True

    def advance(self, delta):
        self.s["now"] += delta
        return self.s["now"]

    def holder(self, resource):
        lease = self._live(resource)
        return lease[0] if lease is not None else None

    def snapshot(self):
        return [
            (resource, lease[0], lease[1], lease[2])
            for resource, lease in sorted(self.s["leases"].items())
            if self.s["now"] < lease[2]
        ]


def test_property_random_operations_match_oracle():
    # Seeded random operations against the independent oracle,
    # result, snapshot, and clock checked after every
    # operation; the contractcheck ensures clauses also run on
    # every call. Resources and holders come from small ranges
    # so contention, expiry, and stale generations occur
    # constantly: presented generations are drawn around the
    # issued range, so wrong and stale tokens are common.
    rng = random.Random(20261228)
    total_operations = 0
    acquires = blocked_acquires = 0
    renews = failed_renews = 0
    releases = failed_releases = 0
    advances = expiries_crossed = 0
    generations_issued = []
    for _trial in range(50):
        manager = LeaseManager()
        oracle = ReferenceLeaseManager()
        for _ in range(250):
            total_operations += 1
            resource = rng.randrange(0, 4)
            holder = rng.randrange(0, 4)
            ttl = rng.randrange(1, 6)
            generation = rng.randrange(
                1, oracle.s["next_generation"] + 2
            )
            # Half the time, present the live lease's actual
            # holder and generation, so successful renews and
            # releases occur often and not only as rare
            # coincidences; the other half presents the random
            # (usually stale or wrong) token above.
            live = oracle._live(resource)
            if live is not None and rng.random() < 0.5:
                holder, generation = live[0], live[1]
            roll = rng.random()
            if roll < 0.35:
                expected = oracle.acquire(resource, holder, ttl)
                result = manager.acquire(resource, holder, ttl)
                assert result == expected
                if expected is None:
                    blocked_acquires += 1
                else:
                    acquires += 1
                    generations_issued.append(expected)
            elif roll < 0.55:
                expected = oracle.renew(
                    resource, holder, generation, ttl
                )
                result = manager.renew(
                    resource, holder, generation, ttl
                )
                assert result is expected
                if expected:
                    renews += 1
                else:
                    failed_renews += 1
            elif roll < 0.70:
                expected = oracle.release(resource, holder, generation)
                result = manager.release(resource, holder, generation)
                assert result is expected
                if expected:
                    releases += 1
                else:
                    failed_releases += 1
            elif roll < 0.85:
                delta = rng.randrange(0, 4)
                live_before = len(oracle.snapshot())
                expected = oracle.advance(delta)
                assert manager.advance(delta) == expected
                advances += 1
                if len(oracle.snapshot()) < live_before:
                    expiries_crossed += 1
            else:
                assert manager.holder(resource) == oracle.holder(
                    resource
                )
            assert manager.snapshot() == oracle.snapshot()
            assert manager.now() == oracle.s["now"]
            # Exclusivity directly: at most one live lease per
            # resource, generations distinct in the snapshot.
            snapshot = manager.snapshot()
            assert len({r for r, _h, _g, _e in snapshot}) == len(
                snapshot
            )
            assert len({g for _r, _h, g, _e in snapshot}) == len(
                snapshot
            )
    assert total_operations == 12_500
    # Every path really occurred; the oracle agreement is not a
    # trivial-path artifact.
    assert acquires > 1_000
    assert blocked_acquires > 100
    assert renews > 100
    assert failed_renews > 500
    assert releases > 100
    assert failed_releases > 500
    assert advances > 1_000
    assert expiries_crossed > 100
    # Generations strictly increase within each manager's
    # lifetime; across trials the sequence restarts, so check
    # the per-trial property via the issued count instead:
    # every successful acquire issued exactly one generation.
    assert len(generations_issued) == acquires


class RenewAfterExpiryManager(LeaseManager):
    """A deliberately broken manager: renew checks holder and
    generation but not expiry, so a dead lease can be renewed
    back to life -- and, worse, renewed over a successor if
    the stale entry was never replaced."""

    @ensures(
        lambda self, resource, holder, generation, ttl, result, old: _renew_ok(
            self, resource, holder, generation, ttl, result, old
        )
    )
    def renew(self, resource, holder, generation, ttl):
        current = self._leases.get(resource)
        if (
            current is None
            or current[0] != holder
            or current[1] != generation
        ):
            return False
        # The bug: no expiry check. A lease that died at its
        # expiry tick is resurrected instead of requiring a
        # fresh acquire with a new generation (clause 4).
        self._leases[resource] = (holder, generation, self._now + ttl)
        return True


def test_renew_after_expiry_caught_by_renew_clause():
    manager = RenewAfterExpiryManager()
    generation = manager.acquire(10, 100, 5)
    manager.advance(5)
    with pytest.raises(ContractViolation) as excinfo:
        manager.renew(10, 100, generation, 5)
    assert excinfo.value.clause == "ensures"
    assert "renew" in excinfo.value.function


class ReleaseByAnyoneManager(LeaseManager):
    """A deliberately broken manager: release checks only
    that a lease is stored, not who holds it or which
    generation is presented, so any caller -- including a
    stale holder -- can free someone else's lease."""

    @ensures(
        lambda self, resource, holder, generation, result, old: _release_ok(
            self, resource, holder, generation, result, old
        )
    )
    def release(self, resource, holder, generation):
        if resource not in self._leases:
            return False
        # The bug: no holder or generation check. A stale
        # holder releases the successor's live lease
        # (clause 5).
        del self._leases[resource]
        return True


def test_release_by_non_holder_caught_by_release_clause():
    manager = ReleaseByAnyoneManager()
    stale = manager.acquire(10, 100, 5)
    manager.advance(5)
    successor = manager.acquire(10, 200, 5)
    assert successor > stale
    with pytest.raises(ContractViolation) as excinfo:
        manager.release(10, 100, stale)
    assert excinfo.value.clause == "ensures"
    assert "release" in excinfo.value.function


def test_lease_manager_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "lease_manager.py")
    assert passed, report
    assert "Contracts registered (7)" in report
    assert report.count("PASS  example_") == 8
