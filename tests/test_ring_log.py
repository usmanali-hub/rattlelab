"""Tests for the ring-log runtime mirror (demos/ring_log.py)."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from ring_log import RingLog, _read_ok


class ListOracle:
    """Independent reference model: the contract over a plain list.

    Every appended value stays in `all_values` forever, indexed by
    its sequence number. The retained window is derived from the
    contract formulas alone — oldest = max(0, next_seq - capacity),
    length = min(next_seq, capacity) — with no ring buffer and no
    slot arithmetic anywhere.
    """

    def __init__(self, capacity):
        self.capacity = capacity
        self.all_values = []

    @property
    def next_seq(self):
        return len(self.all_values)

    @property
    def oldest(self):
        return max(0, self.next_seq - self.capacity)

    def append(self, value):
        self.all_values.append(value)
        return self.next_seq - 1

    def read(self, seq):
        if self.oldest <= seq < self.next_seq:
            return self.all_values[seq]
        return None

    def entries(self):
        return [(seq, self.all_values[seq]) for seq in range(self.oldest, self.next_seq)]

    def __len__(self):
        return min(self.next_seq, self.capacity)


def test_append_assigns_strictly_increasing_sequences_from_zero():
    log = RingLog(3)
    seqs = [log.append(value) for value in (10, 20, 30, 40, 50, 60, 70)]
    # Sequences keep rising through wraparounds; none is reused
    # when its slot comes round again.
    assert seqs == [0, 1, 2, 3, 4, 5, 6]
    assert log.next_seq() == 7


def test_read_returns_retained_entries():
    log = RingLog(4)
    for value in (100, 200, 300):
        log.append(value)
    assert log.read(0) == 100
    assert log.read(1) == 200
    assert log.read(2) == 300


def test_overwritten_entries_read_as_none_not_the_newer_entry():
    log = RingLog(3)
    for value in (10, 20, 30, 40, 50):
        log.append(value)
    # Slot 0 now holds sequence 3's value and slot 1 sequence 4's;
    # reading the overwritten sequences must not return them.
    assert log.read(0) is None
    assert log.read(1) is None
    assert log.read(3) == 40
    assert log.read(4) == 50


def test_future_sequences_read_as_none():
    log = RingLog(3)
    assert log.read(0) is None
    log.append(10)
    log.append(20)
    assert log.read(2) is None
    assert log.read(3) is None
    assert log.read(10**6) is None


def test_boundary_sequences_oldest_and_latest():
    log = RingLog(4)
    for value in range(10):
        log.append(value * 10)
    # Retained: sequences 6..9.
    assert log.oldest_seq() == 6
    assert log.read(5) is None
    assert log.read(6) == 60
    assert log.read(9) == 90
    assert log.read(10) is None


def test_oldest_is_max_zero_next_minus_capacity_at_every_stage():
    log = RingLog(4)
    assert log.oldest_seq() == 0
    for appended in range(1, 13):
        log.append(appended)
        assert log.oldest_seq() == max(0, appended - 4)
        assert len(log) == min(appended, 4)


def test_length_never_exceeds_capacity():
    log = RingLog(5)
    for value in range(100):
        log.append(value)
        assert len(log) <= 5
    assert len(log) == 5
    assert log.capacity() == 5


def test_entries_in_sequence_order_after_multiple_wraparounds():
    log = RingLog(4)
    for value in range(23):
        log.append(value * 10)
    assert log.entries() == [(19, 190), (20, 200), (21, 210), (22, 220)]
    seqs = [seq for seq, _ in log.entries()]
    assert seqs == sorted(seqs)


def test_entries_before_filling_and_on_empty():
    log = RingLog(4)
    assert log.entries() == []
    log.append(7)
    log.append(8)
    assert log.entries() == [(0, 7), (1, 8)]


def test_capacity_one_keeps_only_the_latest():
    log = RingLog(1)
    assert [log.append(value) for value in (7, 8, 9)] == [0, 1, 2]
    assert len(log) == 1
    assert log.oldest_seq() == 2
    assert log.read(0) is None
    assert log.read(1) is None
    assert log.read(2) == 9
    assert log.entries() == [(2, 9)]


def test_reads_and_entries_do_not_change_the_log():
    log = RingLog(3)
    for value in (10, 20, 30, 40):
        log.append(value)
    before = log.entries()
    assert log.read(1) == 20
    assert log.read(0) is None
    assert log.entries() == before
    # The next append continues the sequence; reads consumed none.
    assert log.append(50) == 4
    assert log.entries() == [(2, 30), (3, 40), (4, 50)]


def test_capacity_must_be_positive():
    with pytest.raises(ValueError):
        RingLog(0)
    with pytest.raises(ValueError):
        RingLog(-3)


def test_out_of_range_inputs_rejected_and_change_nothing():
    log = RingLog(3)
    log.append(5)
    with pytest.raises(ContractViolation):
        log.append(-1)
    with pytest.raises(ContractViolation):
        log.append(2**64)
    with pytest.raises(ContractViolation):
        log.read(-1)
    assert log.next_seq() == 1
    assert log.entries() == [(0, 5)]


def test_long_run_many_wraparounds_matches_oracle():
    log = RingLog(4)
    oracle = ListOracle(4)
    for value in range(5000):
        assert log.append(value) == oracle.append(value)
        if value % 997 == 0:
            assert log.entries() == oracle.entries()
            assert log.oldest_seq() == oracle.oldest
    assert log.entries() == oracle.entries()
    assert log.oldest_seq() == 4996
    assert log.read(4995) is None
    assert log.read(4996) == 4996
    assert log.read(4999) == 4999
    assert log.read(5000) is None


def test_property_random_sequences_match_list_oracle():
    rng = random.Random(20261222)
    for _trial in range(30):
        capacity = rng.choice([1, 2, 3, 5, 8])
        log = RingLog(capacity)
        oracle = ListOracle(capacity)
        for _ in range(300):
            action = rng.random()
            if action < 0.55:
                value = rng.randrange(0, 10**6)
                assert log.append(value) == oracle.append(value)
            elif action < 0.9:
                # Read anywhere from long-overwritten to future.
                seq = rng.randrange(0, oracle.next_seq + 4)
                assert log.read(seq) == oracle.read(seq)
            else:
                assert log.entries() == oracle.entries()
            assert len(log) == len(oracle)
            assert len(log) <= capacity
            assert log.oldest_seq() == oracle.oldest
            assert log.next_seq() == oracle.next_seq
        assert log.entries() == oracle.entries()


class StaleReadLog(RingLog):
    """A deliberately broken log: read goes straight to the slot
    with no retained-range check, so an overwritten sequence
    returns the newer entry that reused its slot, and a future
    sequence returns whatever the slot happens to hold."""

    @ensures(lambda self, seq, result, old: _read_ok(self, seq, result, old))
    def read(self, seq):
        return self._buf[seq % self._capacity]


def test_stale_read_is_caught_by_read_clause():
    log = StaleReadLog(3)
    for value in (10, 20, 30, 40):
        log.append(value)
    # Sequence 0 was overwritten by sequence 3 (value 40, same
    # slot). The broken read returns 40; the clause requires None.
    with pytest.raises(ContractViolation) as excinfo:
        log.read(0)
    assert excinfo.value.clause == "ensures"
    assert "read" in excinfo.value.function


def test_ring_log_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "ring_log.py")
    assert passed, report
    assert report.count("PASS  example_") == 8
