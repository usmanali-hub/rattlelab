"""Runtime mirror of projects/dedupe-window.

The Rattle project's contract: a bounded-memory duplicate
detector for message/event IDs. It remembers the last N
distinct IDs accepted, in first-acceptance (FIFO) order;
check_and_add(message_id) returns True if the ID is
already held (a duplicate) and False if it is new, in
which case it is recorded. Seven clauses state the
contract:

1. Bounded distinct window: the capacity N is an integer
   of at least 1, fixed at construction. The detector
   holds distinct IDs only, in first-acceptance order,
   oldest first, and size() -- the number of distinct
   IDs currently held -- never exceeds the capacity.
   Memory is bounded by the capacity, however many IDs
   have been seen.
2. A new ID is accepted and recorded: check_and_add
   returns False exactly when the ID is not currently
   held, and records it as the newest held ID. If the
   window was not full the size rises by exactly one; a
   just-added ID is therefore reported as a duplicate on
   an immediate re-check.
3. A duplicate is reported and changes no position:
   check_and_add returns True exactly when the ID is
   currently held, and a duplicate check does not
   refresh the ID's position -- the held IDs, their
   order, the size, and the eviction count are all
   unchanged; only the duplicate counter rises by one.
   This is FIFO, not LRU: re-checking a duplicate never
   extends its life, so a hot duplicate cannot pin
   itself in the window forever.
4. FIFO eviction, and the honest bounded-memory limit:
   when a new ID arrives at a full window, exactly the
   oldest held ID is evicted to make room and the size
   stays at the capacity. An ID is guaranteed to be
   reported as a duplicate only while it is among the
   last N distinct IDs accepted: after N - 1 newer
   distinct IDs it is still held (as the oldest), the
   Nth newer distinct ID evicts it, and from then on it
   may be accepted again as new. Duplicate checks do
   not count towards that N, because they insert
   nothing. Forgetting an evicted ID is the stated
   price of bounded memory, not a bug.
5. Accounting: stats() is (accepted, duplicates,
   evicted) since construction or the last reset.
   accepted == size() + evicted at all times -- every
   accepted ID is either still held or was evicted --
   and accepted + duplicates is exactly the number of
   check_and_add calls. A rejected (invalid) call counts
   in none of them.
6. Queries are exact and pure: contains(message_id) is
   True exactly when the ID is currently held, and
   asking records nothing and refreshes nothing -- a
   contains() on a new ID does not make a later
   check_and_add of it a duplicate. snapshot() is the
   held IDs oldest first, size() is its length, and
   capacity() is the fixed capacity. None of the
   queries changes the model.
7. Reset and invalid input: reset() clears the held IDs
   and all three counters, leaving the capacity
   unchanged, so an ID held before the reset is
   accepted as new after it. Construction rejects a
   non-integer capacity and a capacity below 1.
   check_and_add and contains reject an ID that is not
   an integer in [0, 2**64 - 1], raising ValueError and
   changing nothing, counters included.

This module states the same contract with contractcheck
decorators, in terms of the detector's model -- (held
IDs oldest first, accepted, duplicates, evicted) -- and
checks it at run time. One honest difference from the
Rattle program: Python integers are unbounded, so the
demo checks the u64 ID range explicitly and raises,
while the Rattle program carries u64 IDs by type. IDs
here are integers; a caller with string message IDs
hashes or numbers them first, and that mapping -- and
any collision in it -- is the caller's. The contract
shape -- bounded distinct window, FIFO eviction, no
refresh on duplicate, an evicted ID accepted again --
is the same in both. Runtime checking covers the
executions tried; the Rattle proof would cover all
inputs.

Run the checker:
python -m contractcheck check demos/dedupe_window.py
"""

import random
import sys
from collections import OrderedDict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ensures

U64_MAX = 2**64 - 1


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_id(value):
    return _is_int(value) and 0 <= value <= U64_MAX


def _model(detector):
    """The detector's model -- the contract's vocabulary:
    (held IDs oldest first, accepted, duplicates,
    evicted). The capacity is fixed at construction and
    checked alongside the model, since "the capacity
    never changes" is a statement about it."""
    return (
        tuple(detector._ids),
        detector._accepted,
        detector._duplicates,
        detector._evicted,
    )


def _well_formed(detector):
    """The invariant every state must satisfy: a capacity
    of at least 1, held IDs distinct and within the
    capacity, and every accepted ID either held or
    evicted (clauses 1 and 5)."""
    ids, accepted, duplicates, evicted = _model(detector)
    return (
        _is_int(detector._capacity)
        and detector._capacity >= 1
        and all(_valid_id(message_id) for message_id in ids)
        and len(set(ids)) == len(ids)
        and len(ids) <= detector._capacity
        and accepted == len(ids) + evicted
        and duplicates >= 0
        and evicted >= 0
    )


def _capacity_unchanged(detector, old):
    return detector._capacity == old.self._capacity


def _after_check(ids, capacity, message_id):
    """The held IDs after check_and_add(message_id), by
    the contract's definition: a held ID changes nothing
    (no refresh, clause 3); a new ID joins at the newest
    end, evicting exactly the oldest first if the window
    was full (clauses 2 and 4)."""
    if message_id in ids:
        return ids
    kept = ids[1:] if len(ids) == capacity else ids
    return kept + (message_id,)


def _check_and_add_ok(detector, message_id, result, old):
    old_ids, old_accepted, old_duplicates, old_evicted = _model(
        old.self
    )
    duplicate = message_id in old_ids
    expected_ids = _after_check(
        old_ids, detector._capacity, message_id
    )
    # A duplicate moves nothing but its own counter; a
    # new ID is accepted, and evicts exactly when the
    # window was full (clauses 2, 3, and 4). An unbounded
    # set fails the capacity arm, an evict-newest or
    # refresh-on-duplicate detector fails the exact
    # expected order.
    return (
        result is duplicate
        and _model(detector)
        == (
            expected_ids,
            old_accepted + (0 if duplicate else 1),
            old_duplicates + (1 if duplicate else 0),
            old_evicted
            + (
                1
                if not duplicate
                and len(old_ids) == detector._capacity
                else 0
            ),
        )
        and len(expected_ids) <= detector._capacity
        and _capacity_unchanged(detector, old)
        and _well_formed(detector)
    )


def _contains_ok(detector, message_id, result, old):
    # Exact membership, and pure: asking records nothing
    # and refreshes nothing (clause 6).
    return (
        result is (message_id in _model(old.self)[0])
        and _model(detector) == _model(old.self)
        and _capacity_unchanged(detector, old)
    )


def _size_ok(detector, result, old):
    return (
        result == len(_model(old.self)[0])
        and 0 <= result <= detector._capacity
        and _model(detector) == _model(old.self)
        and _capacity_unchanged(detector, old)
    )


def _capacity_ok(detector, result, old):
    return (
        result == detector._capacity
        and result >= 1
        and _model(detector) == _model(old.self)
        and _capacity_unchanged(detector, old)
    )


def _snapshot_ok(detector, result, old):
    ids = _model(old.self)[0]
    return (
        result == ids
        and len(set(result)) == len(result)
        and len(result) <= detector._capacity
        and _model(detector) == _model(old.self)
        and _capacity_unchanged(detector, old)
    )


def _stats_ok(detector, result, old):
    ids, accepted, duplicates, evicted = _model(old.self)
    return (
        result == (accepted, duplicates, evicted)
        and accepted == len(ids) + evicted
        and _model(detector) == _model(old.self)
        and _capacity_unchanged(detector, old)
    )


def _reset_ok(detector, result, old):
    return (
        result is None
        and _model(detector) == ((), 0, 0, 0)
        and _capacity_unchanged(detector, old)
        and _well_formed(detector)
    )


def _check_id(message_id):
    if not _valid_id(message_id):
        raise ValueError(
            f"message_id must be an integer in "
            f"[0, {U64_MAX}], got {message_id!r}"
        )


class DedupeWindow:
    """Bounded-memory duplicate detector: remembers the
    last ``capacity`` distinct IDs accepted, FIFO.

    capacity: the window size N, an integer of at least
        1, fixed for the life of the detector.

    check_and_add(message_id) returns True if the ID is
    already held (a duplicate; its position is not
    refreshed) and False if it is new, recording it and
    evicting the oldest held ID if the window was full.
    An evicted ID may be accepted again: detection is
    guaranteed only within the last N distinct IDs.
    """

    def __init__(self, capacity):
        if not _is_int(capacity) or capacity < 1:
            raise ValueError(
                f"capacity must be an integer of at least "
                f"1, got {capacity!r}"
            )
        self._capacity = capacity
        # Insertion order is first-acceptance order; a
        # duplicate never re-inserts, so the order is
        # FIFO, not LRU.
        self._ids = OrderedDict()
        self._accepted = 0
        self._duplicates = 0
        self._evicted = 0

    @ensures(
        lambda self, message_id, result, old: _check_and_add_ok(
            self, message_id, result, old
        )
    )
    def check_and_add(self, message_id):
        """True if message_id is already held (duplicate,
        position unchanged); False if new, recording it
        as the newest held ID and evicting the oldest if
        the window was full."""
        _check_id(message_id)
        if message_id in self._ids:
            self._duplicates += 1
            return True
        if len(self._ids) == self._capacity:
            self._ids.popitem(last=False)
            self._evicted += 1
        self._ids[message_id] = None
        self._accepted += 1
        return False

    @ensures(
        lambda self, message_id, result, old: _contains_ok(
            self, message_id, result, old
        )
    )
    def contains(self, message_id):
        """True exactly when message_id is currently held.
        Pure: records nothing, refreshes nothing."""
        _check_id(message_id)
        return message_id in self._ids

    @ensures(lambda self, result, old: _size_ok(self, result, old))
    def size(self):
        """Distinct IDs currently held; never above the
        capacity. Pure."""
        return len(self._ids)

    @ensures(
        lambda self, result, old: _capacity_ok(self, result, old)
    )
    def capacity(self):
        """The fixed window size N. Pure."""
        return self._capacity

    @ensures(
        lambda self, result, old: _snapshot_ok(self, result, old)
    )
    def snapshot(self):
        """The held IDs, oldest first. Pure."""
        return tuple(self._ids)

    @ensures(lambda self, result, old: _stats_ok(self, result, old))
    def stats(self):
        """(accepted, duplicates, evicted) since
        construction or the last reset. Pure."""
        return (self._accepted, self._duplicates, self._evicted)

    @ensures(lambda self, result, old: _reset_ok(self, result, old))
    def reset(self):
        """Clear the held IDs and all counters; the
        capacity is unchanged."""
        self._ids = OrderedDict()
        self._accepted = 0
        self._duplicates = 0
        self._evicted = 0
        return None


def example_just_added_is_duplicate_on_immediate_recheck():
    detector = DedupeWindow(3)
    if detector.check_and_add(42) is not False:
        return False
    # A just-added ID is a duplicate on re-check, and
    # stays one however often it is re-checked.
    for _ in range(5):
        if detector.check_and_add(42) is not True:
            return False
    return (
        detector.size() == 1
        and detector.snapshot() == (42,)
        and detector.stats() == (1, 5, 0)
    )


def example_size_never_exceeds_capacity_fifo_eviction():
    detector = DedupeWindow(3)
    for message_id in (1, 2, 3, 4, 5, 6, 7):
        if detector.check_and_add(message_id) is not False:
            return False
        if detector.size() > 3:
            return False
    # Only the last three distinct IDs are held, oldest
    # first; the first four were evicted in order.
    return (
        detector.snapshot() == (5, 6, 7)
        and detector.size() == 3
        and detector.stats() == (7, 0, 4)
    )


def example_evicted_id_accepted_again_at_the_boundary():
    detector = DedupeWindow(3)
    detector.check_and_add(10)
    # N - 1 = 2 newer distinct IDs: 10 is still held, as
    # the oldest, and still reported as a duplicate.
    detector.check_and_add(11)
    detector.check_and_add(12)
    if detector.snapshot() != (10, 11, 12):
        return False
    if detector.check_and_add(10) is not True:
        return False
    # The Nth newer distinct ID evicts it; from then on
    # it is accepted again as new -- the bounded-memory
    # limit, stated rather than hidden.
    detector.check_and_add(13)
    if detector.snapshot() != (11, 12, 13):
        return False
    if detector.check_and_add(10) is not False:
        return False
    return detector.snapshot() == (12, 13, 10)


def example_duplicate_does_not_refresh_position():
    detector = DedupeWindow(3)
    for message_id in (1, 2, 3):
        detector.check_and_add(message_id)
    # Re-checking 1 many times does not move it: this is
    # FIFO, not LRU, so the next new ID still evicts 1,
    # not 2.
    for _ in range(10):
        if detector.check_and_add(1) is not True:
            return False
    if detector.snapshot() != (1, 2, 3):
        return False
    detector.check_and_add(4)
    return (
        detector.snapshot() == (2, 3, 4)
        and detector.contains(1) is False
    )


def example_contains_is_pure_and_records_nothing():
    detector = DedupeWindow(2)
    # Asking about a new ID does not record it: the
    # later check_and_add is still new, not a duplicate.
    if detector.contains(7) is not False:
        return False
    if detector.contains(7) is not False:
        return False
    if detector.check_and_add(7) is not False:
        return False
    detector.check_and_add(8)
    # Asking about a held ID does not refresh it either.
    if detector.contains(7) is not True:
        return False
    detector.check_and_add(9)
    return (
        detector.snapshot() == (8, 9)
        and detector.stats() == (3, 0, 1)
    )


def example_accounting_accepted_is_size_plus_evicted():
    detector = DedupeWindow(2)
    calls = 0
    for message_id in (1, 2, 2, 3, 1, 4, 4, 5):
        detector.check_and_add(message_id)
        calls += 1
        accepted, duplicates, evicted = detector.stats()
        if accepted != detector.size() + evicted:
            return False
        if accepted + duplicates != calls:
            return False
    # Accepted 1,2,3, then 1 again after its eviction,
    # then 4,5; 2 and 4 were each duplicated once. Held
    # are the last two distinct, the rest evicted.
    return (
        detector.snapshot() == (4, 5)
        and detector.stats() == (6, 2, 4)
        and detector.capacity() == 2
    )


def example_capacity_one_reset_and_invalid_inputs():
    detector = DedupeWindow(1)
    if detector.check_and_add(5) is not False:
        return False
    if detector.check_and_add(5) is not True:
        return False
    # Capacity 1: every new ID evicts the previous one,
    # which may then be accepted again.
    if detector.check_and_add(6) is not False:
        return False
    if detector.check_and_add(5) is not False:
        return False
    # Reset forgets everything but the capacity.
    detector.reset()
    if detector.snapshot() != () or detector.stats() != (0, 0, 0):
        return False
    if detector.capacity() != 1:
        return False
    if detector.check_and_add(5) is not False:
        return False
    # Invalid capacities and IDs are rejected, changing
    # nothing, counters included.
    for capacity in (0, -1, 2.5, True, "3", None):
        try:
            DedupeWindow(capacity)
        except ValueError:
            continue
        return False
    before = _model(detector)
    for bad in (-1, U64_MAX + 1, 1.5, True, "5", None):
        for operation in (detector.check_and_add, detector.contains):
            try:
                operation(bad)
            except ValueError:
                continue
            return False
    return _model(detector) == before


def example_random_operations_match_oracle():
    # Independent oracle: a plain list, membership by
    # scan, eviction by popping the front -- the naive
    # definition, no OrderedDict, no shared code.
    rng = random.Random(20270101)
    for _trial in range(60):
        capacity = rng.randrange(1, 9)
        detector = DedupeWindow(capacity)
        held = []
        accepted = duplicates = evicted = 0
        for _ in range(80):
            message_id = rng.randrange(0, capacity * 2 + 3)
            if rng.random() < 0.75:
                expected = message_id in held
                if detector.check_and_add(message_id) is not expected:
                    return False
                if expected:
                    duplicates += 1
                else:
                    if len(held) == capacity:
                        held.pop(0)
                        evicted += 1
                    held.append(message_id)
                    accepted += 1
            else:
                if detector.contains(message_id) is not (
                    message_id in held
                ):
                    return False
            if detector.snapshot() != tuple(held):
                return False
            if detector.size() != len(held):
                return False
            if detector.stats() != (accepted, duplicates, evicted):
                return False
    return True
