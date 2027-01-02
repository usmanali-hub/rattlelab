"""Tests for the g-counter runtime mirror
(demos/g_counter.py)."""

import copy
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from g_counter import (
    U64_MAX,
    GCounter,
    _increment_ok,
    _merge_ok,
    _model,
)


def test_starts_at_zero_with_own_slot_present():
    counter = GCounter(7)
    assert counter.replica_id() == 7
    assert counter.value() == 0
    assert counter.snapshot() == ((7, 0),)
    assert counter.count(7) == 0
    assert _model(counter) == (7, ((7, 0),))


def test_invalid_construction_rejected_not_repaired():
    for replica_id in (-1, U64_MAX + 1, 1.5, True, "7", None):
        with pytest.raises(ValueError):
            GCounter(replica_id)


def test_increment_exact_by_default_by_n_and_by_zero():
    counter = GCounter(1)
    assert counter.increment() == 1
    assert counter.increment(4) == 5
    # Increment by n adds exactly n locally; by 0, nothing.
    assert counter.increment(0) == 5
    assert counter.increment(10) == 15
    assert counter.snapshot() == ((1, 15),)
    assert counter.value() == 15


def test_increment_touches_only_the_own_slot():
    counter = GCounter(1)
    peer = GCounter(2)
    counter.increment(5)
    peer.increment(3)
    counter.merge(peer)
    assert counter.increment(2) == 10
    # Replica 2's slot is exactly what the merge brought
    # in; incrementing here cannot raise it.
    assert counter.snapshot() == ((1, 7), (2, 3))
    assert peer.snapshot() == ((2, 3),)


def test_value_is_sum_of_per_replica_counts():
    counters = [GCounter(replica) for replica in (1, 2, 3)]
    for counter, amount in zip(counters, (2, 3, 5)):
        counter.increment(amount)
    hub = GCounter(9)
    for counter in counters:
        hub.merge(counter)
    assert hub.snapshot() == ((1, 2), (2, 3), (3, 5), (9, 0))
    assert hub.value() == 2 + 3 + 5
    assert hub.value() == sum(
        count for _replica, count in hub.snapshot()
    )
    assert hub.count(2) == 3
    # A replica never seen counts as 0, not an error.
    assert hub.count(12345) == 0


def test_queries_are_pure():
    counter = GCounter(1)
    peer = GCounter(2)
    counter.increment(4)
    peer.increment(6)
    counter.merge(peer)
    before = _model(counter)
    assert counter.value() == 10
    assert counter.count(1) == 4
    assert counter.count(99) == 0
    assert counter.snapshot() == ((1, 4), (2, 6))
    assert counter.replica_id() == 1
    assert _model(counter) == before


def test_merge_is_per_replica_maximum_over_the_union():
    left = GCounter(1)
    right = GCounter(2)
    left.increment(5)
    right.increment(3)
    # Left learns replica 2 whole; its own 5 is neither
    # lost nor doubled.
    assert left.merge(right) == 8
    assert left.snapshot() == ((1, 5), (2, 3))
    # Right then learns replica 1 from left's merged
    # state, and both agree.
    assert right.merge(left) == 8
    assert right.snapshot() == ((1, 5), (2, 3))
    # A replica known to only one side joins the union,
    # zero slot included.
    third = GCounter(3)
    assert left.merge(third) == 8
    assert left.snapshot() == ((1, 5), (2, 3), (3, 0))


def test_merge_never_decreases_and_leaves_other_unchanged():
    counter = GCounter(1)
    peer = GCounter(2)
    counter.increment(9)
    peer.increment(1)
    peer_before = _model(peer)
    value_before = counter.value()
    assert counter.merge(peer) >= value_before
    assert counter.merge(peer) >= peer.value()
    assert _model(peer) == peer_before
    # The other counter gained nothing from being merged:
    # merging is one-directional until peer merges back.
    assert peer.value() == 1
    assert peer.count(1) == 0


def test_merge_idempotent_duplicate_delivery_and_self():
    counter = GCounter(1)
    peer = GCounter(2)
    counter.increment(2)
    peer.increment(6)
    counter.merge(peer)
    settled = counter.snapshot()
    for _ in range(5):
        assert counter.merge(peer) == 8
        assert counter.merge(counter) == 8
        assert counter.snapshot() == settled


def test_merge_commutative():
    sources = []
    for replica, amount in ((1, 2), (2, 3), (3, 5)):
        source = GCounter(replica)
        source.increment(amount)
        sources.append(source)
    forward = GCounter(10)
    backward = GCounter(11)
    for source in sources:
        forward.merge(source)
    for source in reversed(sources):
        backward.merge(source)
    assert forward.value() == backward.value() == 10
    for replica, amount in ((1, 2), (2, 3), (3, 5)):
        assert forward.count(replica) == amount
        assert backward.count(replica) == amount


def test_merge_associative():
    first, second, third = GCounter(1), GCounter(2), GCounter(3)
    first.increment(2)
    second.increment(3)
    third.increment(5)
    # (first + second) + third, grouped through an
    # intermediate counter.
    left_group = GCounter(20)
    left_group.merge(first)
    left_group.merge(second)
    left = GCounter(21)
    left.merge(left_group)
    left.merge(third)
    # first + (second + third).
    right_group = GCounter(22)
    right_group.merge(second)
    right_group.merge(third)
    right = GCounter(23)
    right.merge(first)
    right.merge(right_group)
    assert left.value() == right.value() == 10
    for replica, amount in ((1, 2), (2, 3), (3, 5)):
        assert left.count(replica) == amount
        assert right.count(replica) == amount


def test_stale_merge_loses_nothing():
    counter = GCounter(1)
    peer = GCounter(2)
    counter.increment(5)
    peer.merge(counter)
    # A stale copy of the peer: replica 1 at 5, replica
    # 2 at 0, taken before either side moves on.
    stale = copy.deepcopy(peer)
    counter.increment(2)
    peer.increment(4)
    counter.merge(peer)
    assert counter.snapshot() == ((1, 7), (2, 4))
    # Redelivering the stale copy, however often, drops
    # no count back down.
    for _ in range(3):
        assert counter.merge(stale) == 11
        assert counter.snapshot() == ((1, 7), (2, 4))


def test_merging_an_older_copy_of_itself_loses_nothing():
    counter = GCounter(1)
    counter.increment(3)
    older = copy.deepcopy(counter)
    counter.increment(4)
    # The older copy is component-wise at or below the
    # current state, so merging it is a no-op.
    assert counter.merge(older) == 7
    assert counter.snapshot() == ((1, 7),)


def test_replicas_converge_after_full_sync():
    counters = [GCounter(replica) for replica in (1, 2, 3, 4)]
    for counter, amount in zip(counters, (1, 2, 3, 4)):
        counter.increment(amount)
    # Partial, uneven gossip first: values disagree.
    counters[0].merge(counters[1])
    counters[2].merge(counters[3])
    assert counters[0].value() == 3
    assert counters[2].value() == 7
    # Everyone merges everyone: same snapshot, same
    # value, the sum of every replica's increments.
    for counter in counters:
        for peer in counters:
            counter.merge(peer)
    snapshots = {counter.snapshot() for counter in counters}
    assert snapshots == {((1, 1), (2, 2), (3, 3), (4, 4))}
    assert {counter.value() for counter in counters} == {10}


def test_fork_bootstraps_new_replica_at_same_value():
    counter = GCounter(1)
    counter.increment(7)
    forked = counter.fork(2)
    assert forked.replica_id() == 2
    assert forked.value() == 7
    assert forked.snapshot() == ((1, 7), (2, 0))
    # The original is unchanged by forking.
    assert counter.snapshot() == ((1, 7),)
    with pytest.raises(ValueError):
        counter.fork(1)
    with pytest.raises(ValueError):
        forked.fork(1)
    with pytest.raises(ValueError):
        forked.fork(2)


def test_fork_is_independent_until_merged():
    counter = GCounter(1)
    counter.increment(7)
    forked = counter.fork(2)
    forked.increment(3)
    counter.increment(1)
    # Each side sees only its own progress...
    assert counter.snapshot() == ((1, 8),)
    assert forked.snapshot() == ((1, 7), (2, 3))
    # ...until they merge, when both hold the maxima.
    counter.merge(forked)
    forked.merge(counter)
    assert counter.snapshot() == ((1, 8), (2, 3))
    assert forked.snapshot() == ((1, 8), (2, 3))
    assert counter.value() == forked.value() == 11


def test_invalid_inputs_raise_and_change_nothing():
    counter = GCounter(1)
    peer = GCounter(2)
    counter.increment(3)
    peer.increment(4)
    counter.merge(peer)
    before = _model(counter)
    for bad_amount in (-1, -100, 1.5, True, "1", None):
        with pytest.raises(ValueError):
            counter.increment(bad_amount)
        assert _model(counter) == before
    for bad_id in (-1, U64_MAX + 1, 1.5, True, "1", None):
        with pytest.raises(ValueError):
            counter.count(bad_id)
        with pytest.raises(ValueError):
            counter.fork(bad_id)
        assert _model(counter) == before
    # Already-known fork IDs would share a slot.
    for known_id in (1, 2):
        with pytest.raises(ValueError):
            counter.fork(known_id)
        assert _model(counter) == before
    for not_a_counter in (None, 3, ((1, 3),), "counter"):
        with pytest.raises(ValueError):
            counter.merge(not_a_counter)
        assert _model(counter) == before
    assert counter.value() == 7


def test_own_slot_stops_at_u64_ceiling_instead_of_wrapping():
    counter = GCounter(9)
    assert counter.increment(U64_MAX) == U64_MAX
    with pytest.raises(ValueError):
        counter.increment(1)
    assert counter.value() == U64_MAX
    assert counter.snapshot() == ((9, U64_MAX),)
    # Increment by 0 at the ceiling is still a no-op.
    assert counter.increment(0) == U64_MAX


def test_replica_id_boundaries():
    low = GCounter(0)
    high = GCounter(U64_MAX)
    low.increment(1)
    high.increment(2)
    assert low.merge(high) == 3
    assert low.snapshot() == ((0, 1), (U64_MAX, 2))
    assert low.replica_id() == 0
    assert high.replica_id() == U64_MAX


class ReferenceGCounter:
    """Independent oracle: the naive definition. One plain
    dict per replica; increment adds to the own key,
    merge takes the per-key maximum written out as a
    loop. No shared code with the demo."""

    def __init__(self, replica_id):
        self.replica_id = replica_id
        self.counts = {replica_id: 0}

    def increment(self, amount):
        self.counts[self.replica_id] += amount
        return sum(self.counts.values())

    def merge_counts(self, other_counts):
        for replica, count in other_counts.items():
            if count > self.counts.get(replica, 0) or (
                replica not in self.counts
            ):
                self.counts[replica] = count
        return sum(self.counts.values())

    def model(self):
        return (self.replica_id, tuple(sorted(self.counts.items())))


def test_property_random_operations_match_oracle():
    # Seeded random operations across several replicas
    # against the naive dict-based oracle, model checked
    # after every operation; the contractcheck ensures
    # clauses also run on every call. The mix covers
    # increments, merges between live replicas, merges of
    # stale copies captured earlier, pure queries, invalid
    # inputs, and forks adding new replicas. Each trial
    # ends with a full sync: every replica merges every
    # other and all must converge on the per-replica
    # maxima.
    rng = random.Random(20270102)
    operations = 0
    increments = increment_total = zero_increments = 0
    merges = merges_changed = merges_unchanged = 0
    stale_merges = stale_unchanged = 0
    queries = invalid = forks = stale_captured = 0
    convergences = 0
    max_value = 0
    for _trial in range(50):
        replicas = rng.randrange(3, 6)
        counters = [
            GCounter(replica) for replica in range(1, replicas + 1)
        ]
        oracle = [
            ReferenceGCounter(replica)
            for replica in range(1, replicas + 1)
        ]
        stale = []
        next_fork_id = 100
        last_value = [0] * replicas
        for _ in range(250):
            operations += 1
            index = rng.randrange(len(counters))
            counter = counters[index]
            reference = oracle[index]
            roll = rng.random()
            if roll < 0.45:
                amount = rng.randrange(0, 6)
                expected = reference.increment(amount)
                assert counter.increment(amount) == expected
                increments += 1
                increment_total += amount
                if amount == 0:
                    zero_increments += 1
            elif roll < 0.70:
                peer = rng.randrange(len(counters))
                before = counter.snapshot()
                expected = reference.merge_counts(oracle[peer].counts)
                assert counter.merge(counters[peer]) == expected
                merges += 1
                if counter.snapshot() == before:
                    merges_unchanged += 1
                else:
                    merges_changed += 1
            elif roll < 0.80 and stale:
                stale_counter, stale_counts = stale[
                    rng.randrange(len(stale))
                ]
                before = counter.snapshot()
                expected = reference.merge_counts(stale_counts)
                assert counter.merge(stale_counter) == expected
                stale_merges += 1
                if counter.snapshot() == before:
                    stale_unchanged += 1
            elif roll < 0.88:
                assert counter.value() == sum(
                    reference.counts.values()
                )
                probe = rng.choice(
                    list(reference.counts) + [999, 1000]
                )
                assert counter.count(probe) == reference.counts.get(
                    probe, 0
                )
                assert counter.snapshot() == reference.model()[1]
                assert counter.replica_id() == reference.replica_id
                queries += 1
            elif roll < 0.94:
                before = _model(counter)
                bad = rng.randrange(4)
                with pytest.raises(ValueError):
                    if bad == 0:
                        counter.increment(-1)
                    elif bad == 1:
                        counter.count(-1)
                    elif bad == 2:
                        counter.fork(reference.replica_id)
                    else:
                        counter.merge(None)
                assert _model(counter) == before
                invalid += 1
            elif len(counters) < 8:
                forked = counter.fork(next_fork_id)
                forked_reference = ReferenceGCounter(next_fork_id)
                forked_reference.counts = dict(reference.counts)
                forked_reference.counts[next_fork_id] = 0
                assert _model(forked) == forked_reference.model()
                assert forked.value() == counter.value()
                counters.append(forked)
                oracle.append(forked_reference)
                last_value.append(forked.value())
                next_fork_id += 1
                forks += 1
            else:
                peer = rng.randrange(len(counters))
                before = counter.snapshot()
                expected = reference.merge_counts(oracle[peer].counts)
                assert counter.merge(counters[peer]) == expected
                merges += 1
                if counter.snapshot() == before:
                    merges_unchanged += 1
                else:
                    merges_changed += 1
            if rng.random() < 0.04:
                stale.append(
                    (copy.deepcopy(counter), dict(reference.counts))
                )
                stale_captured += 1
            assert _model(counter) == reference.model()
            assert counter.value() == sum(reference.counts.values())
            # The value of a replica never decreases, under
            # increment or merge alike.
            assert counter.value() >= last_value[index]
            last_value[index] = counter.value()
            max_value = max(max_value, counter.value())
        # Full sync: the converged snapshot is the
        # per-replica maximum over every oracle, and every
        # replica reaches it.
        global_maxima = {}
        for reference in oracle:
            for replica, count in reference.counts.items():
                if count > global_maxima.get(replica, 0) or (
                    replica not in global_maxima
                ):
                    global_maxima[replica] = count
        for counter in counters:
            for peer in counters:
                counter.merge(peer)
        expected_snapshot = tuple(sorted(global_maxima.items()))
        for counter in counters:
            assert counter.snapshot() == expected_snapshot
            assert counter.value() == sum(global_maxima.values())
        convergences += 1
    assert operations == 12_500
    # Every path really occurred; the oracle agreement is
    # not a trivial-path artifact.
    assert increments > 2_000
    assert increment_total > 2_000
    assert merges > 1_000
    assert merges_changed > 1_000
    assert merges_unchanged > 100
    assert stale_merges > 100
    assert stale_unchanged > 100
    assert queries > 100
    assert invalid > 100
    assert forks > 100
    assert convergences == 50


class SumMergeCounter(GCounter):
    """A deliberately broken counter: merge adds the other
    side's counts instead of taking the maximum, so
    history both sides share is counted twice."""

    @ensures(
        lambda self, other, result, old: _merge_ok(
            self, other, result, old
        )
    )
    def merge(self, other):
        for replica, count in other._counts.items():
            # The bug: summing shared history (clause 4).
            self._counts[replica] = (
                self._counts.get(replica, 0) + count
            )
        return sum(self._counts.values())


def test_sum_merge_caught_by_merge_clause():
    counter = SumMergeCounter(1)
    peer = SumMergeCounter(2)
    counter.increment(2)
    # First merge has no shared history to double-count.
    assert peer.merge(counter) == 2
    peer.increment(1)
    # Merging back sums replica 1's 2 with itself: value
    # 5 where the maxima sum to 3.
    with pytest.raises(ContractViolation) as excinfo:
        counter.merge(peer)
    assert excinfo.value.clause == "ensures"
    assert "merge" in excinfo.value.function


class LastWriterWinsCounter(GCounter):
    """A deliberately broken counter: merge overwrites each
    slot with the other side's count, last writer wins,
    so a stale state drops newer increments back down."""

    @ensures(
        lambda self, other, result, old: _merge_ok(
            self, other, result, old
        )
    )
    def merge(self, other):
        for replica, count in other._counts.items():
            # The bug: overwriting instead of maximum
            # (clauses 4 and 6).
            self._counts[replica] = count
        return sum(self._counts.values())


def test_last_writer_wins_merge_caught_by_merge_clause():
    counter = LastWriterWinsCounter(1)
    peer = LastWriterWinsCounter(2)
    counter.increment(5)
    assert peer.merge(counter) == 5
    counter.increment(2)
    peer.increment(1)
    # Peer's view of replica 1 is stale (5, not 7);
    # overwriting with it loses 2 increments.
    with pytest.raises(ContractViolation) as excinfo:
        counter.merge(peer)
    assert excinfo.value.clause == "ensures"
    assert "merge" in excinfo.value.function


class IncrementAllCounter(GCounter):
    """A deliberately broken counter: increment raises
    every known slot, not just its own, inflating other
    replicas' counts."""

    @ensures(
        lambda self, amount, result, old: _increment_ok(
            self, amount, result, old
        )
    )
    def increment(self, amount=1):
        for replica in self._counts:
            # The bug: every slot rises (clause 2).
            self._counts[replica] += amount
        return sum(self._counts.values())


def test_increment_all_caught_by_increment_clause():
    counter = IncrementAllCounter(1)
    peer = GCounter(2)
    peer.increment(3)
    assert counter.merge(peer) == 3
    with pytest.raises(ContractViolation) as excinfo:
        counter.increment(1)
    assert excinfo.value.clause == "ensures"
    assert "increment" in excinfo.value.function


def test_g_counter_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "g_counter.py")
    assert passed, report
    assert "Contracts registered (7)" in report
    assert report.count("PASS  example_") == 8
