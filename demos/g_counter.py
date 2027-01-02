"""Runtime mirror of projects/g-counter.

The Rattle project's contract: a grow-only CRDT counter
(a G-Counter). Each replica owns one slot, increments
only its own slot, and merges by taking the per-replica
maximum, so replicas that exchange state in any order,
any number of times, converge on the same value with no
increment lost and none counted twice. Seven clauses
state the contract:

1. Shape and identity: a counter belongs to one replica,
   named by a u64 replica ID fixed at construction. Its
   state is a map from replica ID to that replica's
   count, its own ID always present (starting at 0),
   every count in [0, 2**64 - 1]. snapshot() is the map
   as (replica, count) pairs sorted by replica, known
   zero slots included.
2. Increment is exact and local: increment(n), n a
   non-negative integer (default 1), adds exactly n to
   this replica's own slot and to no other slot, and
   returns the new value, which is therefore exactly n
   more than before. The value never decreases under
   increment; increment(0) changes nothing. There is
   deliberately no decrement and no reset: grow-only is
   the contract, not a missing feature.
3. Value is the sum: value() is exactly the sum of the
   per-replica counts in snapshot(), and count(r) is
   r's stored count, or 0 for a replica never seen.
   value(), count(), snapshot(), and replica_id() are
   pure queries; asking changes nothing.
4. Merge is per-replica maximum: merge(other) sets each
   replica's count to the maximum of the two counters'
   counts for that replica, over the union of the
   replicas either side knows, and returns the new
   value. No count ever decreases under merge, so the
   value after a merge is at least each side's value
   before it, and it equals the sum of the per-replica
   maxima. The other counter is unchanged.
5. Merge algebra: merge is idempotent (merging the same
   state again, or merging itself, changes nothing),
   commutative, and associative, because per-replica
   maximum is. Delivery order and duplicate delivery
   therefore do not matter: replicas that have merged
   the same set of states hold the same counts and the
   same value, whatever order they merged in.
6. A stale merge loses nothing: merging an older copy
   of a counter -- one whose counts are component-wise
   at or below the current counts -- changes nothing.
   Increments learned since the stale copy was taken
   survive it, and merging a newer state and then a
   stale one leaves the newer state in place.
7. Fork and invalid input: fork(new_replica_id), for an
   ID not already known to this counter, returns a new
   counter for that replica carrying a copy of these
   counts (plus its own zero slot), with the same value;
   this counter is unchanged, and the fork then
   increments only its own slot. Construction rejects a
   replica ID that is not an integer in [0, 2**64 - 1];
   increment rejects a negative or non-integer amount
   and an amount that would push the own slot past
   2**64 - 1; count and fork reject an invalid ID, fork
   also an already-known one; merge rejects anything
   that is not a well-formed GCounter. Every rejection
   raises and changes nothing.

This module states the same contract with contractcheck
decorators, in terms of the counter's model -- (own
replica ID, sorted (replica, count) pairs) -- and checks
it at run time. One honest difference from the Rattle
program: Python integers are unbounded, so the demo
checks the u64 ranges explicitly and raises, while the
Rattle program carries u64 IDs and counts by type (its
value() needs a requires clause that the sum fits u64;
the demo's value() does not). Replica IDs here are
integers; a caller with named replicas numbers them
first, and keeping those IDs unique across live replicas
is the caller's deployment obligation -- two live
replicas sharing one ID increment the same slot, and
maximum-merge then keeps only the larger, losing the
rest. The contract shape -- own-slot increment,
per-replica-maximum merge, value as the sum, stale
merges powerless -- is the same in both. Runtime
checking covers the executions tried; the Rattle proof
would cover all inputs.

Run the checker:
python -m contractcheck check demos/g_counter.py
"""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ensures

U64_MAX = 2**64 - 1


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_id(value):
    return _is_int(value) and 0 <= value <= U64_MAX


def _model(counter):
    """The counter's model -- the contract's vocabulary:
    (own replica ID, (replica, count) pairs sorted by
    replica, known zero slots included)."""
    return (
        counter._replica_id,
        tuple(sorted(counter._counts.items())),
    )


def _well_formed(counter):
    """The invariant every state must satisfy: a valid own
    ID present in the map, every replica ID and count in
    u64 range (clause 1). Distinctness and order come
    from the map and the sort in _model."""
    return (
        _valid_id(counter._replica_id)
        and isinstance(counter._counts, dict)
        and counter._replica_id in counter._counts
        and all(
            _valid_id(replica)
            and _is_int(count)
            and 0 <= count <= U64_MAX
            for replica, count in counter._counts.items()
        )
    )


def _total(pairs):
    return sum(count for _replica, count in pairs)


def _after_increment(pairs, replica_id, amount):
    """The pairs after increment(amount) by replica_id, by
    the contract's definition: exactly that replica's
    slot rises by exactly amount, every other slot
    untouched (clause 2)."""
    return tuple(
        (replica, count + amount if replica == replica_id else count)
        for replica, count in pairs
    )


def _merged_pairs(pairs, other_pairs):
    """The pairs after merging, by the contract's
    definition: per-replica maximum over the union of
    the replicas either side knows (clause 4). Maximum
    is what makes merge idempotent, commutative, and
    associative (clause 5) and a stale merge powerless
    (clause 6); summing instead double-counts shared
    history, and taking the other side's counts
    wholesale loses increments the other side never saw."""
    merged = dict(pairs)
    for replica, count in other_pairs:
        if count > merged.get(replica, 0) or replica not in merged:
            merged[replica] = count
    return tuple(sorted(merged.items()))


def _increment_ok(counter, amount, result, old):
    old_id, old_pairs = _model(old.self)
    expected = _after_increment(old_pairs, old_id, amount)
    # Exact and local: the model is the old model with
    # only the own slot raised by amount, and the result
    # is the old value plus exactly amount, so the value
    # never decreases (clause 2). An increment that also
    # raised other slots, or raised the own slot by the
    # wrong amount, fails the exact expected model.
    return (
        _model(counter) == (old_id, expected)
        and result == _total(old_pairs) + amount
        and result == _total(expected)
        and result >= _total(old_pairs)
        and _well_formed(counter)
    )


def _merge_ok(counter, other, result, old):
    old_id, old_pairs = _model(old.self)
    other_id, other_pairs = _model(old.other)
    expected = _merged_pairs(old_pairs, other_pairs)
    # Per-replica maximum over the union, value the sum
    # of the maxima, at least each side's old value, the
    # other counter untouched (clauses 4 and 6). A
    # sum-merge fails the exact expected pairs by
    # double-counting, a last-writer-wins merge fails
    # them by dropping a count back down.
    return (
        _model(counter) == (old_id, expected)
        and result == _total(expected)
        and result >= _total(old_pairs)
        and result >= _total(other_pairs)
        and _model(other) == (other_id, other_pairs)
        and _well_formed(counter)
    )


def _value_ok(counter, result, old):
    _old_id, old_pairs = _model(old.self)
    return (
        result == _total(old_pairs)
        and result >= 0
        and _model(counter) == _model(old.self)
    )


def _count_ok(counter, replica_id, result, old):
    _old_id, old_pairs = _model(old.self)
    return (
        result == dict(old_pairs).get(replica_id, 0)
        and _model(counter) == _model(old.self)
    )


def _snapshot_ok(counter, result, old):
    _old_id, old_pairs = _model(old.self)
    return (
        result == old_pairs
        and result == tuple(sorted(result))
        and len({replica for replica, _count in result})
        == len(result)
        and _total(result) == _total(old_pairs)
        and _model(counter) == _model(old.self)
    )


def _fork_ok(counter, new_replica_id, result, old):
    old_id, old_pairs = _model(old.self)
    expected = tuple(
        sorted((dict(old_pairs) | {new_replica_id: 0}).items())
    )
    # The fork carries a copy of these counts plus its
    # own zero slot, at the same value, and this counter
    # is unchanged (clause 7).
    return (
        isinstance(result, GCounter)
        and _model(result) == (new_replica_id, expected)
        and _total(expected) == _total(old_pairs)
        and _model(counter) == (old_id, old_pairs)
        and _well_formed(result)
    )


def _replica_id_ok(counter, result, old):
    return (
        result == old.self._replica_id
        and _valid_id(result)
        and _model(counter) == _model(old.self)
    )


def _check_id(replica_id):
    if not _valid_id(replica_id):
        raise ValueError(
            f"replica_id must be an integer in "
            f"[0, {U64_MAX}], got {replica_id!r}"
        )


class GCounter:
    """Grow-only CRDT counter: each replica increments
    only its own slot; merge takes the per-replica
    maximum, so state can be exchanged in any order, any
    number of times, with no increment lost or counted
    twice.

    replica_id: this replica's ID, an integer in
        [0, 2**64 - 1], fixed for the life of the
        counter. Replica IDs must be unique across live
        replicas; assigning them is the caller's
        deployment obligation.

    increment(amount) adds amount to the own slot only
    and returns the new value. merge(other) folds
    other's counts in by per-replica maximum and returns
    the new value. value() is the sum of all slots.
    There is no decrement and no reset.
    """

    def __init__(self, replica_id):
        _check_id(replica_id)
        self._replica_id = replica_id
        # Known replica -> its count. The own slot is
        # present from construction, at zero, so a fork
        # or a merge can see that this ID is taken.
        self._counts = {replica_id: 0}

    @ensures(
        lambda self, amount, result, old: _increment_ok(
            self, amount, result, old
        )
    )
    def increment(self, amount=1):
        """Add amount (default 1) to this replica's own
        slot only; return the new value, exactly amount
        more than before. Grow-only: a negative amount
        is rejected, not applied."""
        if not _is_int(amount) or amount < 0:
            raise ValueError(
                f"amount must be a non-negative integer, "
                f"got {amount!r}"
            )
        if self._counts[self._replica_id] + amount > U64_MAX:
            raise ValueError(
                f"increment of {amount} would push replica "
                f"{self._replica_id} past {U64_MAX}"
            )
        self._counts[self._replica_id] += amount
        return sum(self._counts.values())

    @ensures(
        lambda self, other, result, old: _merge_ok(
            self, other, result, old
        )
    )
    def merge(self, other):
        """Fold other in by per-replica maximum over the
        union of known replicas; return the new value.
        Idempotent, commutative, associative; merging a
        stale copy changes nothing. Other is unchanged."""
        if not isinstance(other, GCounter) or not _well_formed(other):
            raise ValueError(
                f"other must be a well-formed GCounter, "
                f"got {other!r}"
            )
        for replica, count in other._counts.items():
            if count > self._counts.get(replica, 0) or (
                replica not in self._counts
            ):
                self._counts[replica] = count
        return sum(self._counts.values())

    @ensures(lambda self, result, old: _value_ok(self, result, old))
    def value(self):
        """The counter's value: the sum of the per-replica
        counts. Pure."""
        return sum(self._counts.values())

    @ensures(
        lambda self, replica_id, result, old: _count_ok(
            self, replica_id, result, old
        )
    )
    def count(self, replica_id):
        """replica_id's stored count, or 0 if that replica
        has never been seen. Pure."""
        _check_id(replica_id)
        return self._counts.get(replica_id, 0)

    @ensures(
        lambda self, result, old: _snapshot_ok(self, result, old)
    )
    def snapshot(self):
        """The state as (replica, count) pairs sorted by
        replica, known zero slots included. Pure; the
        tuple is a copy, so holding it cannot mutate the
        counter."""
        return tuple(sorted(self._counts.items()))

    @ensures(
        lambda self, new_replica_id, result, old: _fork_ok(
            self, new_replica_id, result, old
        )
    )
    def fork(self, new_replica_id):
        """A new counter for new_replica_id carrying a copy
        of these counts plus its own zero slot, at the
        same value; this counter is unchanged. The new ID
        must not already be known here: forking onto a
        known ID would put two live replicas on one slot.
        (Uniqueness against replicas this counter has
        never seen is still the caller's obligation.)"""
        _check_id(new_replica_id)
        if new_replica_id in self._counts:
            raise ValueError(
                f"replica_id {new_replica_id} is already "
                f"known to this counter"
            )
        forked = GCounter(new_replica_id)
        forked._counts = dict(self._counts)
        forked._counts[new_replica_id] = 0
        return forked

    @ensures(
        lambda self, result, old: _replica_id_ok(self, result, old)
    )
    def replica_id(self):
        """This counter's own replica ID, fixed at
        construction. Pure."""
        return self._replica_id


def example_increment_is_exact_local_and_grow_only():
    counter = GCounter(1)
    if counter.value() != 0 or counter.snapshot() != ((1, 0),):
        return False
    if counter.increment() != 1:
        return False
    if counter.increment(4) != 5:
        return False
    # Increment by 0 is a no-op; the value never goes
    # down, and there is no decrement to call.
    if counter.increment(0) != 5:
        return False
    other = GCounter(2)
    other.increment(3)
    counter.merge(other)
    before = counter.snapshot()
    if counter.increment(2) != 10:
        return False
    # Only the own slot moved: replica 2's count is
    # exactly what the merge brought in.
    return (
        before == ((1, 5), (2, 3))
        and counter.snapshot() == ((1, 7), (2, 3))
        and counter.count(2) == 3
        and counter.count(99) == 0
    )


def example_merge_takes_per_replica_maximum():
    left = GCounter(1)
    right = GCounter(2)
    left.increment(5)
    right.increment(3)
    # Each side learns the other's slot whole; neither
    # side's own increments are lost or doubled.
    if left.merge(right) != 8:
        return False
    if right.merge(left) != 8:
        return False
    return (
        left.snapshot() == ((1, 5), (2, 3))
        and right.snapshot() == ((1, 5), (2, 3))
        and left.value() == right.value() == 8
    )


def example_merge_is_idempotent_and_self_merge_is_a_no_op():
    counter = GCounter(1)
    peer = GCounter(2)
    counter.increment(2)
    peer.increment(6)
    counter.merge(peer)
    settled = counter.snapshot()
    # Duplicate delivery, and merging itself, change
    # nothing: the same state merged again is not
    # counted again.
    for _ in range(5):
        if counter.merge(peer) != 8:
            return False
        if counter.merge(counter) != 8:
            return False
    return counter.snapshot() == settled == ((1, 2), (2, 6))


def example_merge_is_commutative_and_associative():
    sources = []
    for replica, amount in ((1, 2), (2, 3), (3, 5)):
        source = GCounter(replica)
        source.increment(amount)
        sources.append(source)
    first, second, third = sources
    # Commutative: opposite delivery orders, same counts.
    forward = GCounter(10)
    backward = GCounter(11)
    for source in sources:
        forward.merge(source)
    for source in reversed(sources):
        backward.merge(source)
    # Associative: (first + second) + third against
    # first + (second + third), grouping by intermediate
    # counters.
    left_group = GCounter(20)
    left_group.merge(first)
    left_group.merge(second)
    left = GCounter(21)
    left.merge(left_group)
    left.merge(third)
    right_group = GCounter(22)
    right_group.merge(second)
    right_group.merge(third)
    right = GCounter(23)
    right.merge(first)
    right.merge(right_group)
    return all(
        counter.value() == 10
        and counter.count(1) == 2
        and counter.count(2) == 3
        and counter.count(3) == 5
        for counter in (forward, backward, left, right)
    )


def example_stale_merge_loses_nothing():
    counter = GCounter(1)
    peer = GCounter(2)
    counter.increment(5)
    peer.merge(counter)
    # A stale copy of the peer, taken before it learns
    # more: replica 1 at 5, replica 2 at 0.
    stale = peer.fork(3)
    # The live replicas move on, then sync.
    counter.increment(2)
    peer.increment(4)
    counter.merge(peer)
    if counter.snapshot() != ((1, 7), (2, 4)):
        return False
    # Merging the stale copy afterwards drops nothing
    # back down, however often it is redelivered.
    for _ in range(3):
        if counter.merge(stale) != 11:
            return False
    return counter.snapshot() == ((1, 7), (2, 4), (3, 0))


def example_fork_bootstraps_a_new_replica_then_converges():
    counter = GCounter(1)
    counter.increment(7)
    forked = counter.fork(2)
    # The fork starts at the same value with its own
    # zero slot; the original is unchanged.
    if forked.value() != 7 or forked.snapshot() != ((1, 7), (2, 0)):
        return False
    if counter.snapshot() != ((1, 7),):
        return False
    forked.increment(3)
    # Until they merge, each sees only its own progress;
    # after merging both ways they agree exactly.
    if counter.value() != 7 or forked.value() != 10:
        return False
    counter.merge(forked)
    forked.merge(counter)
    return (
        counter.snapshot() == forked.snapshot() == ((1, 7), (2, 3))
        and counter.value() == forked.value() == 10
        and counter.replica_id() == 1
        and forked.replica_id() == 2
    )


def example_invalid_inputs_rejected_and_change_nothing():
    counter = GCounter(1)
    counter.increment(3)
    before = _model(counter)
    for bad_id in (-1, U64_MAX + 1, 1.5, True, "1", None):
        for operation in (GCounter, counter.count, counter.fork):
            try:
                operation(bad_id)
            except ValueError:
                continue
            return False
    # Forking onto a known ID would share a slot.
    try:
        counter.fork(1)
    except ValueError:
        pass
    else:
        return False
    for bad_amount in (-1, -100, 1.5, True, "1", None):
        try:
            counter.increment(bad_amount)
        except ValueError:
            continue
        return False
    for not_a_counter in (None, 3, ((1, 3),), "counter"):
        try:
            counter.merge(not_a_counter)
        except ValueError:
            continue
        return False
    if _model(counter) != before:
        return False
    # The own slot stops at the u64 ceiling instead of
    # wrapping: one more increment is rejected whole.
    ceiling = GCounter(9)
    ceiling.increment(U64_MAX)
    try:
        ceiling.increment(1)
    except ValueError:
        pass
    else:
        return False
    return ceiling.value() == U64_MAX and counter.value() == 3


def example_random_operations_match_oracle():
    # Independent oracle: one plain dict per replica,
    # increment by adding to the own key, merge by
    # per-key maximum written out as a loop -- the naive
    # definition, no shared code with the demo.
    rng = random.Random(20270102)
    for _trial in range(60):
        replicas = rng.randrange(2, 6)
        counters = [GCounter(replica) for replica in range(replicas)]
        oracle = [{replica: 0} for replica in range(replicas)]
        stale = []
        for _ in range(80):
            index = rng.randrange(replicas)
            roll = rng.random()
            if roll < 0.5:
                amount = rng.randrange(0, 5)
                oracle[index][index] += amount
                if counters[index].increment(amount) != sum(
                    oracle[index].values()
                ):
                    return False
            elif roll < 0.85 or not stale:
                peer = rng.randrange(replicas)
                for replica, count in oracle[peer].items():
                    if count > oracle[index].get(replica, 0) or (
                        replica not in oracle[index]
                    ):
                        oracle[index][replica] = count
                if counters[index].merge(counters[peer]) != sum(
                    oracle[index].values()
                ):
                    return False
            else:
                stale_counter, stale_oracle = stale[
                    rng.randrange(len(stale))
                ]
                for replica, count in stale_oracle.items():
                    if count > oracle[index].get(replica, 0) or (
                        replica not in oracle[index]
                    ):
                        oracle[index][replica] = count
                if counters[index].merge(stale_counter) != sum(
                    oracle[index].values()
                ):
                    return False
            if rng.random() < 0.05:
                fork_id = 1000 + len(stale)
                stale.append(
                    (counters[index].fork(fork_id),
                     dict(oracle[index]) | {fork_id: 0})
                )
            if counters[index].snapshot() != tuple(
                sorted(oracle[index].items())
            ):
                return False
            if counters[index].value() != sum(oracle[index].values()):
                return False
        # Full sync: everyone merges everyone, so all
        # replicas converge on the per-replica maxima.
        for counter in counters:
            for peer in counters:
                counter.merge(peer)
        snapshots = {counter.snapshot() for counter in counters}
        if len(snapshots) != 1:
            return False
    return True
