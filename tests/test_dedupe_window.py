"""Tests for the dedupe-window runtime mirror
(demos/dedupe_window.py)."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from dedupe_window import (
    U64_MAX,
    DedupeWindow,
    _check_and_add_ok,
    _model,
)


def test_starts_empty_with_fixed_capacity():
    detector = DedupeWindow(3)
    assert detector.capacity() == 3
    assert detector.size() == 0
    assert detector.snapshot() == ()
    assert detector.stats() == (0, 0, 0)
    assert _model(detector) == ((), 0, 0, 0)


def test_invalid_construction_rejected_not_repaired():
    for capacity in (0, -1, -100, 2.5, True, "3", None):
        with pytest.raises(ValueError):
            DedupeWindow(capacity)


def test_just_added_is_duplicate_on_immediate_recheck():
    detector = DedupeWindow(3)
    assert detector.check_and_add(42) is False
    for _ in range(5):
        assert detector.check_and_add(42) is True
    assert detector.snapshot() == (42,)
    assert detector.size() == 1
    assert detector.stats() == (1, 5, 0)


def test_new_ids_recorded_oldest_first_size_rises_by_one():
    detector = DedupeWindow(4)
    for expected_size, message_id in enumerate((10, 20, 30), start=1):
        assert detector.check_and_add(message_id) is False
        assert detector.size() == expected_size
    assert detector.snapshot() == (10, 20, 30)
    assert detector.stats() == (3, 0, 0)


def test_size_never_exceeds_capacity_however_many_seen():
    detector = DedupeWindow(3)
    for message_id in range(100):
        assert detector.check_and_add(message_id) is False
        assert detector.size() == min(message_id + 1, 3)
        assert detector.size() <= detector.capacity()
    assert detector.snapshot() == (97, 98, 99)
    assert detector.stats() == (100, 0, 97)


def test_fifo_eviction_oldest_first():
    detector = DedupeWindow(3)
    for message_id in (1, 2, 3):
        detector.check_and_add(message_id)
    detector.check_and_add(4)
    assert detector.snapshot() == (2, 3, 4)
    detector.check_and_add(5)
    assert detector.snapshot() == (3, 4, 5)
    assert detector.stats() == (5, 0, 2)


def test_eviction_boundary_n_minus_one_still_held_nth_evicts():
    # Capacity 3: after 2 newer distinct IDs, 10 is still
    # held as the oldest; the 3rd newer distinct ID
    # evicts it, and it may then be accepted again.
    detector = DedupeWindow(3)
    detector.check_and_add(10)
    detector.check_and_add(11)
    detector.check_and_add(12)
    assert detector.snapshot() == (10, 11, 12)
    assert detector.check_and_add(10) is True
    detector.check_and_add(13)
    assert detector.snapshot() == (11, 12, 13)
    assert detector.contains(10) is False
    assert detector.check_and_add(10) is False
    assert detector.snapshot() == (12, 13, 10)


def test_duplicate_does_not_refresh_position():
    # FIFO, not LRU: re-checking the oldest ID, however
    # often, does not extend its life.
    detector = DedupeWindow(3)
    for message_id in (1, 2, 3):
        detector.check_and_add(message_id)
    for _ in range(10):
        assert detector.check_and_add(1) is True
        assert detector.snapshot() == (1, 2, 3)
    detector.check_and_add(4)
    assert detector.snapshot() == (2, 3, 4)
    assert detector.stats() == (4, 10, 1)


def test_duplicates_do_not_count_towards_eviction():
    # Only newer *distinct* IDs age an ID out; a stream
    # of duplicates of other IDs evicts nothing.
    detector = DedupeWindow(2)
    detector.check_and_add(1)
    detector.check_and_add(2)
    for _ in range(20):
        assert detector.check_and_add(2) is True
    assert detector.snapshot() == (1, 2)
    assert detector.check_and_add(1) is True
    assert detector.stats() == (2, 21, 0)


def test_contains_exact_pure_and_records_nothing():
    detector = DedupeWindow(2)
    assert detector.contains(7) is False
    assert detector.contains(7) is False
    # Asking did not record it.
    assert detector.check_and_add(7) is False
    detector.check_and_add(8)
    assert detector.contains(7) is True
    assert detector.contains(8) is True
    assert detector.contains(9) is False
    # Asking did not refresh 7 either.
    detector.check_and_add(9)
    assert detector.snapshot() == (8, 9)
    assert detector.stats() == (3, 0, 1)


def test_queries_change_nothing():
    detector = DedupeWindow(3)
    for message_id in (1, 2, 3, 4):
        detector.check_and_add(message_id)
    before = _model(detector)
    assert detector.contains(2) is True
    assert detector.size() == 3
    assert detector.capacity() == 3
    assert detector.snapshot() == (2, 3, 4)
    assert detector.stats() == (4, 0, 1)
    assert _model(detector) == before


def test_accounting_accepted_is_size_plus_evicted():
    detector = DedupeWindow(2)
    calls = 0
    for message_id in (1, 2, 2, 3, 1, 4, 4, 5):
        detector.check_and_add(message_id)
        calls += 1
        accepted, duplicates, evicted = detector.stats()
        assert accepted == detector.size() + evicted
        assert accepted + duplicates == calls
    assert detector.snapshot() == (4, 5)
    assert detector.stats() == (6, 2, 4)


def test_capacity_one():
    detector = DedupeWindow(1)
    assert detector.check_and_add(5) is False
    assert detector.check_and_add(5) is True
    assert detector.check_and_add(6) is False
    assert detector.snapshot() == (6,)
    # 5 was evicted by 6, so it is accepted again -- and
    # evicts 6 in turn.
    assert detector.check_and_add(5) is False
    assert detector.snapshot() == (5,)
    assert detector.stats() == (3, 1, 2)


def test_reset_clears_ids_and_counters_keeps_capacity():
    detector = DedupeWindow(2)
    for message_id in (1, 2, 2, 3):
        detector.check_and_add(message_id)
    detector.reset()
    assert _model(detector) == ((), 0, 0, 0)
    assert detector.capacity() == 2
    # Held before the reset, accepted as new after it.
    assert detector.check_and_add(3) is False
    assert detector.check_and_add(3) is True
    assert detector.stats() == (1, 1, 0)


def test_invalid_ids_raise_and_change_nothing():
    detector = DedupeWindow(3)
    detector.check_and_add(1)
    before = _model(detector)
    for bad in (-1, U64_MAX + 1, 1.5, True, "1", None):
        with pytest.raises(ValueError):
            detector.check_and_add(bad)
        with pytest.raises(ValueError):
            detector.contains(bad)
        assert _model(detector) == before
    assert detector.stats() == (1, 0, 0)


def test_id_range_boundaries():
    detector = DedupeWindow(2)
    assert detector.check_and_add(0) is False
    assert detector.check_and_add(U64_MAX) is False
    assert detector.check_and_add(0) is True
    assert detector.check_and_add(U64_MAX) is True
    assert detector.snapshot() == (0, U64_MAX)


def test_held_ids_always_distinct():
    detector = DedupeWindow(4)
    for message_id in (1, 2, 1, 3, 2, 4, 5, 3, 6, 1):
        detector.check_and_add(message_id)
        snapshot = detector.snapshot()
        assert len(set(snapshot)) == len(snapshot)
        assert detector.size() == len(snapshot)


class ReferenceDedupeWindow:
    """Independent oracle: the naive definition. Held IDs
    in a plain list, membership by scan, eviction by
    popping the front. No OrderedDict, no shared code
    with the demo."""

    def __init__(self, capacity):
        self.capacity = capacity
        self.held = []
        self.accepted = 0
        self.duplicates = 0
        self.evicted = 0

    def check_and_add(self, message_id):
        if message_id in self.held:
            self.duplicates += 1
            return True
        if len(self.held) == self.capacity:
            self.held.pop(0)
            self.evicted += 1
        self.held.append(message_id)
        self.accepted += 1
        return False

    def model(self):
        return (
            tuple(self.held),
            self.accepted,
            self.duplicates,
            self.evicted,
        )


def test_property_random_operations_match_oracle():
    # Seeded random operations against the naive
    # list-based oracle, model checked after every
    # operation; the contractcheck ensures clause also
    # runs on every call. Capacities include 1, the ID
    # pool is only about twice the capacity so duplicates
    # and evictions are frequent, and the mix covers
    # check_and_add, contains, pure queries, invalid IDs,
    # and resets.
    rng = random.Random(20270101)
    operations = 0
    accepted = duplicates = evicted = 0
    reaccepted_after_eviction = 0
    contains_hits = contains_misses = 0
    queries = invalid = resets = 0
    max_size = 0
    for _trial in range(50):
        capacity = rng.randrange(1, 9)
        detector = DedupeWindow(capacity)
        oracle = ReferenceDedupeWindow(capacity)
        ever_evicted = set()
        for _ in range(250):
            operations += 1
            roll = rng.random()
            if roll < 0.65:
                message_id = rng.randrange(0, capacity * 2 + 3)
                was_evicted = (
                    message_id in ever_evicted
                    and message_id not in oracle.held
                )
                before_held = list(oracle.held)
                expected = oracle.check_and_add(message_id)
                assert detector.check_and_add(message_id) is expected
                if expected:
                    duplicates += 1
                else:
                    accepted += 1
                    if was_evicted:
                        reaccepted_after_eviction += 1
                    if len(before_held) == capacity:
                        evicted += 1
                        ever_evicted.add(before_held[0])
            elif roll < 0.80:
                message_id = rng.randrange(0, capacity * 2 + 3)
                expected = message_id in oracle.held
                assert detector.contains(message_id) is expected
                if expected:
                    contains_hits += 1
                else:
                    contains_misses += 1
            elif roll < 0.90:
                assert detector.size() == len(oracle.held)
                assert detector.capacity() == capacity
                assert detector.snapshot() == tuple(oracle.held)
                assert detector.stats() == (
                    oracle.accepted,
                    oracle.duplicates,
                    oracle.evicted,
                )
                queries += 1
            elif roll < 0.95:
                before = _model(detector)
                with pytest.raises(ValueError):
                    detector.check_and_add(
                        rng.choice((-1, U64_MAX + 1))
                    )
                assert _model(detector) == before
                invalid += 1
            else:
                detector.reset()
                oracle = ReferenceDedupeWindow(capacity)
                ever_evicted = set()
                resets += 1
            assert _model(detector) == oracle.model()
            assert detector.size() <= capacity
            assert len(set(detector.snapshot())) == detector.size()
            max_size = max(max_size, detector.size())
    assert operations == 12_500
    # Every path really occurred; the oracle agreement is
    # not a trivial-path artifact.
    assert accepted > 2_000
    assert duplicates > 1_000
    assert evicted > 1_000
    assert reaccepted_after_eviction > 100
    assert contains_hits > 100
    assert contains_misses > 100
    assert queries > 100
    assert invalid > 100
    assert resets > 100
    assert max_size == 8


class UnboundedSetDetector(DedupeWindow):
    """A deliberately broken detector: it remembers every
    ID ever accepted and never evicts, so memory grows
    without bound and no ID is ever accepted again."""

    @ensures(
        lambda self, message_id, result, old: _check_and_add_ok(
            self, message_id, result, old
        )
    )
    def check_and_add(self, message_id):
        if message_id in self._ids:
            self._duplicates += 1
            return True
        # The bug: no eviction at capacity (clauses 1
        # and 4).
        self._ids[message_id] = None
        self._accepted += 1
        return False


def test_unbounded_set_caught_by_check_and_add_clause():
    detector = UnboundedSetDetector(2)
    assert detector.check_and_add(1) is False
    assert detector.check_and_add(2) is False
    with pytest.raises(ContractViolation) as excinfo:
        detector.check_and_add(3)
    assert excinfo.value.clause == "ensures"
    assert "check_and_add" in excinfo.value.function


class EvictNewestDetector(DedupeWindow):
    """A deliberately broken detector: at a full window
    it evicts the newest held ID instead of the oldest,
    so recent IDs are forgotten first."""

    @ensures(
        lambda self, message_id, result, old: _check_and_add_ok(
            self, message_id, result, old
        )
    )
    def check_and_add(self, message_id):
        if message_id in self._ids:
            self._duplicates += 1
            return True
        if len(self._ids) == self._capacity:
            # The bug: evicting the newest, not the
            # oldest (clause 4).
            self._ids.popitem(last=True)
            self._evicted += 1
        self._ids[message_id] = None
        self._accepted += 1
        return False


def test_evict_newest_caught_by_check_and_add_clause():
    detector = EvictNewestDetector(3)
    for message_id in (1, 2, 3):
        assert detector.check_and_add(message_id) is False
    with pytest.raises(ContractViolation) as excinfo:
        detector.check_and_add(4)
    assert excinfo.value.clause == "ensures"
    assert "check_and_add" in excinfo.value.function


class RefreshOnDuplicateDetector(DedupeWindow):
    """A deliberately broken detector: a duplicate check
    moves the ID to the newest end (LRU), so a hot
    duplicate never ages out."""

    @ensures(
        lambda self, message_id, result, old: _check_and_add_ok(
            self, message_id, result, old
        )
    )
    def check_and_add(self, message_id):
        if message_id in self._ids:
            # The bug: refreshing the position on a
            # duplicate (clause 3).
            self._ids.move_to_end(message_id)
            self._duplicates += 1
            return True
        if len(self._ids) == self._capacity:
            self._ids.popitem(last=False)
            self._evicted += 1
        self._ids[message_id] = None
        self._accepted += 1
        return False


def test_refresh_on_duplicate_caught_by_check_and_add_clause():
    detector = RefreshOnDuplicateDetector(3)
    for message_id in (1, 2, 3):
        assert detector.check_and_add(message_id) is False
    with pytest.raises(ContractViolation) as excinfo:
        detector.check_and_add(1)
    assert excinfo.value.clause == "ensures"
    assert "check_and_add" in excinfo.value.function


def test_dedupe_window_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "dedupe_window.py")
    assert passed, report
    assert "Contracts registered (7)" in report
    assert report.count("PASS  example_") == 8
