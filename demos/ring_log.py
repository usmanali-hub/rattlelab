"""Runtime mirror of projects/ring-log.

The Rattle project's contract: capacity is fixed at
construction; append returns a strictly increasing sequence
number (0, 1, 2, ..., never reused, even after the ring wraps);
the length is min(next_seq, capacity) and never exceeds the
capacity; the oldest retained sequence is
max(0, next_seq - capacity); read(seq) returns the entry if and
only if it has not been overwritten (oldest <= seq < next_seq),
and None for overwritten and future sequences alike; entries
come back in sequence order, oldest first. This module states
the same contract with contractcheck decorators, in terms of
the log's model (the retained (sequence, value) pairs in
sequence order), and checks it at run time on a real ring
buffer. Values are u64, as in the Rattle program. One honest
difference: Python sequence numbers are unbounded, while the
Rattle program's are u64, so its append carries a requires
clause that the next sequence has not reached the u64 maximum.
Runtime checking covers the executions tried; the Rattle proof
would cover all inputs.

Run the checker:  python -m contractcheck check demos/ring_log.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ContractViolation, ensures, requires

U64_MAX = 2**64 - 1


def _oldest(log):
    """The oldest retained sequence: max(0, next_seq - capacity)."""
    return max(0, log._next_seq - log._capacity)


def _model(log):
    """The retained entries in sequence order — the contract's
    vocabulary. Entry with sequence s lives in slot s % capacity;
    the model reads the slots oldest-first, never raw slot order."""
    return [
        (seq, log._buf[seq % log._capacity])
        for seq in range(_oldest(log), log._next_seq)
    ]


def _state(log):
    return (list(log._buf), log._next_seq, log._capacity)


def _append_ok(log, value, result, old):
    before = _model(old.self)
    # The retained window after appending: the old entries plus
    # the new one, keeping only the last `capacity` of them —
    # when the log was full, the oldest entry falls out.
    expected = (before + [(result, value)])[-log._capacity :]
    return (
        result == old.self._next_seq
        and log._next_seq == old.self._next_seq + 1
        and result not in [seq for seq, _ in before]
        and _model(log) == expected
        and len(_model(log)) == min(log._next_seq, log._capacity)
        and len(_model(log)) <= log._capacity
        and _oldest(log) == max(0, log._next_seq - log._capacity)
        and log._capacity == old.self._capacity
    )


def _read_ok(log, seq, result, old):
    retained = dict(_model(old.self))
    if _oldest(old.self) <= seq < old.self._next_seq:
        expected_ok = result == retained[seq]
    else:
        # Overwritten (seq below the oldest retained) and future
        # (seq at or past the next sequence) both read as None —
        # never as the newer entry that reused the slot.
        expected_ok = result is None
    return expected_ok and _state(log) == _state(old.self)


def _entries_ok(log, result, old):
    seqs = [seq for seq, _ in result]
    return (
        result == _model(old.self)
        and seqs == list(range(_oldest(old.self), old.self._next_seq))
        and len(result) <= log._capacity
        and _state(log) == _state(old.self)
    )


class RingLog:
    """An append-only ring log with sequence numbers.

    capacity: fixed at construction, at least 1. Once the log
        holds `capacity` entries, each append overwrites the
        oldest retained entry; sequence numbers keep increasing
        regardless and are never reused.
    """

    def __init__(self, capacity):
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        self._buf = [0] * capacity
        self._next_seq = 0
        self._capacity = capacity

    @requires(lambda self, value: 0 <= value <= U64_MAX)
    @ensures(lambda self, value, result, old: _append_ok(self, value, result, old))
    def append(self, value):
        """Append value, overwriting the oldest entry if full.
        Returns the entry's sequence number: strictly increasing
        across appends, never reused after wraparound."""
        seq = self._next_seq
        self._buf[seq % self._capacity] = value
        self._next_seq += 1
        return seq

    @requires(lambda self, seq: seq >= 0)
    @ensures(lambda self, seq, result, old: _read_ok(self, seq, result, old))
    def read(self, seq):
        """The entry with sequence `seq`, or None if it has been
        overwritten or not yet written. Reading changes nothing."""
        if _oldest(self) <= seq < self._next_seq:
            return self._buf[seq % self._capacity]
        return None

    @ensures(lambda self, result, old: _entries_ok(self, result, old))
    def entries(self):
        """All retained entries as (sequence, value) pairs, in
        sequence order, oldest first."""
        return _model(self)

    @ensures(
        lambda self, result, old: result == max(0, old.self._next_seq - self._capacity)
        and _state(self) == _state(old.self)
    )
    def oldest_seq(self):
        """The oldest retained sequence: max(0, next_seq - capacity)."""
        return _oldest(self)

    @ensures(
        lambda self, result, old: result == old.self._next_seq
        and _state(self) == _state(old.self)
    )
    def next_seq(self):
        """The sequence the next append will return."""
        return self._next_seq

    def __len__(self):
        return min(self._next_seq, self._capacity)

    def capacity(self):
        return self._capacity


def example_sequence_numbers_start_at_zero_and_increase():
    log = RingLog(3)
    seqs = [log.append(value) for value in (10, 20, 30, 40, 50)]
    # Wraparound does not reuse sequence numbers: 3 and 4 are new
    # sequences even though they land in slots 0 and 1 again.
    return seqs == [0, 1, 2, 3, 4] and log.next_seq() == 5


def example_read_returns_the_appended_entry():
    log = RingLog(4)
    log.append(100)
    log.append(200)
    log.append(300)
    return log.read(0) == 100 and log.read(1) == 200 and log.read(2) == 300


def example_overwritten_entries_read_as_none():
    log = RingLog(3)
    for value in (10, 20, 30, 40):
        log.append(value)
    # Sequence 0 was overwritten by sequence 3 in slot 0. Reading
    # 0 must give None, never sequence 3's value.
    return log.read(0) is None and log.read(3) == 40 and log.read(1) == 20


def example_future_and_boundary_reads():
    log = RingLog(3)
    for value in (10, 20, 30, 40, 50):
        log.append(value)
    # Retained sequences are 2, 3, 4. Boundaries: oldest - 1 is
    # gone, oldest and next_seq - 1 are present, next_seq and
    # beyond are future.
    return (
        log.oldest_seq() == 2
        and log.read(1) is None
        and log.read(2) == 30
        and log.read(4) == 50
        and log.read(5) is None
        and log.read(1000) is None
    )


def example_oldest_is_max_zero_next_minus_capacity():
    log = RingLog(4)
    stages = [log.oldest_seq()]
    for value in range(6):
        log.append(value)
        stages.append(log.oldest_seq())
    # next_seq runs 0..6 against capacity 4, so the oldest
    # retained sequence is max(0, next_seq - 4) at each stage.
    return stages == [0, 0, 0, 0, 0, 1, 2] and len(log) == 4


def example_entries_in_sequence_order_after_wraparounds():
    log = RingLog(4)
    for value in range(11):
        log.append(value * 10)
    # Two full wraparounds and more: retained sequences 7..10,
    # oldest first, however the slots happen to lie.
    return log.entries() == [(7, 70), (8, 80), (9, 90), (10, 100)]


def example_capacity_one_keeps_only_the_latest():
    log = RingLog(1)
    seqs = [log.append(value) for value in (7, 8, 9)]
    return (
        seqs == [0, 1, 2]
        and len(log) == 1
        and log.oldest_seq() == 2
        and log.read(0) is None
        and log.read(1) is None
        and log.read(2) == 9
        and log.entries() == [(2, 9)]
    )


def example_out_of_range_inputs_rejected():
    log = RingLog(3)
    log.append(5)
    for operation in (
        lambda: log.append(-1),
        lambda: log.append(2**64),
        lambda: log.read(-1),
    ):
        try:
            operation()
        except ContractViolation:
            continue
        return False
    # Rejected calls changed nothing: the next sequence is still 1.
    return log.next_seq() == 1 and log.read(0) == 5
