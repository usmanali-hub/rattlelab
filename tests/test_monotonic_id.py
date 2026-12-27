"""Tests for the monotonic-id runtime mirror
(demos/monotonic_id.py)."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from monotonic_id import (
    U64_MAX,
    MonotonicIdGenerator,
    _encode,
    _next_ok,
)


def cell_clock(cell):
    return lambda: cell[0]


def test_starts_empty():
    generator = MonotonicIdGenerator(7, cell_clock([100]))
    assert generator.snapshot() == (None, 0, None, 0, None)
    assert generator.last_id() is None
    assert generator.issued_total() == 0
    assert generator.node_id() == 7


def test_invalid_configuration_rejected():
    clock = cell_clock([0])
    for kwargs in (
        {"node_id": -1},
        {"node_id": 1024},  # does not fit the default 10 node bits
        {"node_id": 1, "counter_bits": 0},
        {"node_id": 1, "node_bits": 0},
        {"node_id": 1, "counter_bits": 60, "node_bits": 4},
        {"node_id": True},
    ):
        with pytest.raises(ValueError):
            MonotonicIdGenerator(clock=clock, **kwargs)
    with pytest.raises(ValueError):
        MonotonicIdGenerator(1, clock=42)


def test_first_id_decodes_to_clock_node_counter_zero():
    generator = MonotonicIdGenerator(7, cell_clock([100]))
    first = generator.next_id()
    assert generator.decode(first) == (100, 7, 0)
    assert first == generator.encode(100, 0)
    assert generator.snapshot() == (100, 0, first, 1, 100)


def test_same_tick_increments_counter():
    generator = MonotonicIdGenerator(3, cell_clock([50]))
    ids = [generator.next_id() for _ in range(5)]
    assert ids == sorted(ids)
    assert len(set(ids)) == 5
    assert [generator.decode(i) for i in ids] == [
        (50, 3, counter) for counter in range(5)
    ]


def test_clock_forward_resets_counter():
    cell = [10]
    generator = MonotonicIdGenerator(1, cell_clock(cell))
    generator.next_id()
    generator.next_id()
    cell[0] = 11
    assert generator.decode(generator.next_id()) == (11, 1, 0)
    cell[0] = 10_000
    assert generator.decode(generator.next_id()) == (10_000, 1, 0)


def test_clock_rollback_never_yields_smaller_or_repeated_id():
    cell = [1000]
    generator = MonotonicIdGenerator(9, cell_clock(cell))
    before = [generator.next_id() for _ in range(3)]
    cell[0] = 100
    after = [generator.next_id() for _ in range(3)]
    assert min(after) > max(before)
    assert len(set(before + after)) == 6
    assert [generator.decode(i) for i in after] == [
        (1000, 9, 3),
        (1000, 9, 4),
        (1000, 9, 5),
    ]
    # The clock catching back up to the logical timestamp
    # continues the counter; passing it resets the counter.
    cell[0] = 1000
    assert generator.decode(generator.next_id()) == (1000, 9, 6)
    cell[0] = 1001
    assert generator.decode(generator.next_id()) == (1001, 9, 0)


def test_rollback_to_zero_still_increases():
    cell = [5]
    generator = MonotonicIdGenerator(0, cell_clock(cell))
    first = generator.next_id()
    cell[0] = 0
    second = generator.next_id()
    assert second > first
    assert generator.decode(second) == (5, 0, 1)


def test_counter_overflow_borrows_next_logical_tick():
    cell = [10]
    generator = MonotonicIdGenerator(
        3, cell_clock(cell), counter_bits=2, node_bits=2
    )
    ids = [generator.next_id() for _ in range(9)]
    assert ids == sorted(ids)
    assert len(set(ids)) == 9
    assert [generator.decode(i) for i in ids] == [
        (10, 3, 0),
        (10, 3, 1),
        (10, 3, 2),
        (10, 3, 3),
        (11, 3, 0),
        (11, 3, 1),
        (11, 3, 2),
        (11, 3, 3),
        (12, 3, 0),
    ]
    # Borrowed ticks run ahead of the stalled clock, and a
    # clock that later reaches a borrowed tick continues
    # its counter instead of restarting it.
    assert generator.snapshot() == (12, 0, ids[-1], 9, 10)
    cell[0] = 12
    assert generator.decode(generator.next_id()) == (12, 3, 1)
    cell[0] = 13
    assert generator.decode(generator.next_id()) == (13, 3, 0)


def test_default_layout_overflow_after_4096_in_one_tick():
    generator = MonotonicIdGenerator(1, cell_clock([42]))
    ids = [generator.next_id() for _ in range(4097)]
    assert len(set(ids)) == 4097
    assert generator.decode(ids[4095]) == (42, 1, 4095)
    assert generator.decode(ids[4096]) == (43, 1, 0)


def test_node_bits_preserved_and_nodes_do_not_collide():
    cell = [77]
    left = MonotonicIdGenerator(5, cell_clock(cell))
    right = MonotonicIdGenerator(6, cell_clock(cell))
    left_ids = [left.next_id() for _ in range(10)]
    right_ids = [right.next_id() for _ in range(10)]
    assert all(left.decode(i)[1] == 5 for i in left_ids)
    assert all(right.decode(i)[1] == 6 for i in right_ids)
    assert not set(left_ids) & set(right_ids)


def test_decode_round_trips_at_field_boundaries():
    generator = MonotonicIdGenerator(1023, cell_clock([0]))
    max_timestamp = (1 << 41) - 1
    for timestamp, counter in (
        (0, 0),
        (0, 4095),
        (1, 1),
        (max_timestamp, 0),
        (max_timestamp, 4095),
    ):
        encoded = generator.encode(timestamp, counter)
        assert 0 <= encoded < (1 << 63)
        assert generator.decode(encoded) == (timestamp, 1023, counter)
    # Encode/decode are pure: they issue nothing.
    assert generator.snapshot() == (None, 0, None, 0, None)


def test_invalid_clock_reading_rejected_and_changes_nothing():
    cell = [10]
    generator = MonotonicIdGenerator(2, cell_clock(cell))
    first = generator.next_id()
    before = generator.snapshot()
    for bad in (-1, 1 << 41, 1.5, "10", None, True):
        cell[0] = bad
        with pytest.raises(ValueError):
            generator.next_id()
        assert generator.snapshot() == before
    cell[0] = 10
    second = generator.next_id()
    assert generator.decode(second) == (10, 2, 1)
    assert second > first


def test_timestamp_field_exhaustion_raises_and_changes_nothing():
    max_timestamp = (1 << 41) - 1
    generator = MonotonicIdGenerator(1, cell_clock([max_timestamp]))
    ids = [generator.next_id() for _ in range(4096)]
    assert generator.decode(ids[-1]) == (max_timestamp, 1, 4095)
    before = generator.snapshot()
    # One more ID in this tick would have to borrow a tick
    # the 41-bit timestamp field cannot hold.
    with pytest.raises(OverflowError):
        generator.next_id()
    assert generator.snapshot() == before
    assert generator.issued_total() == 4096


def test_invalid_encode_decode_rejected_and_change_nothing():
    generator = MonotonicIdGenerator(2, cell_clock([10]))
    generator.next_id()
    before = generator.snapshot()
    for operation in (
        lambda: generator.encode(-1, 0),
        lambda: generator.encode(1 << 41, 0),
        lambda: generator.encode(0, -1),
        lambda: generator.encode(0, 4096),
        lambda: generator.decode(-1),
        lambda: generator.decode(1 << 63),
        lambda: generator.decode(U64_MAX + 1),
    ):
        with pytest.raises(ContractViolation):
            operation()
    assert generator.snapshot() == before


def test_queries_change_nothing():
    generator = MonotonicIdGenerator(4, cell_clock([30]))
    issued = generator.next_id()
    before = generator.snapshot()
    assert generator.last_id() == issued
    assert generator.issued_total() == 1
    assert generator.node_id() == 4
    assert generator.decode(issued) == (30, 4, 0)
    assert generator.snapshot() == before


class ReferenceGenerator:
    """Independent oracle: the contract as plain dict
    arithmetic, written from the plain-English clauses. No
    shared code with the demo: state is a dict, the next
    (timestamp, counter) is decided by comparing the clock
    reading against the dict, and the ID is packed by
    multiplication rather than the demo's shifts."""

    def __init__(self, node_id, counter_bits, node_bits):
        self.node_id = node_id
        self.counter_bits = counter_bits
        self.node_bits = node_bits
        self.s = {
            "timestamp": None,
            "counter": 0,
            "last_id": None,
            "issued": 0,
            "reading": None,
        }

    def snapshot(self):
        s = self.s
        return (
            s["timestamp"],
            s["counter"],
            s["last_id"],
            s["issued"],
            s["reading"],
        )

    def next_id(self, reading):
        s = self.s
        borrowed = False
        if s["timestamp"] is None or reading > s["timestamp"]:
            timestamp, counter = reading, 0
        elif s["counter"] + 1 < 2**self.counter_bits:
            timestamp, counter = s["timestamp"], s["counter"] + 1
        else:
            timestamp, counter = s["timestamp"] + 1, 0
            borrowed = True
        id_value = (
            timestamp * 2 ** (self.node_bits + self.counter_bits)
            + self.node_id * 2**self.counter_bits
            + counter
        )
        s.update(
            timestamp=timestamp,
            counter=counter,
            last_id=id_value,
            issued=s["issued"] + 1,
            reading=reading,
        )
        return id_value, borrowed


def test_property_random_clock_movements_match_oracle():
    rng = random.Random(20261227)
    generations = 0
    ahead = same_tick = behind = borrowed = 0
    for _trial in range(100):
        counter_bits = rng.choice([2, 3, 4])
        node_bits = rng.choice([2, 3])
        node_id = rng.randrange(0, 1 << node_bits)
        cell = [rng.randrange(0, 1000)]
        generator = MonotonicIdGenerator(
            node_id,
            cell_clock(cell),
            counter_bits=counter_bits,
            node_bits=node_bits,
        )
        oracle = ReferenceGenerator(node_id, counter_bits, node_bits)
        seen = set()
        previous = None
        for _ in range(120):
            # Move the injected clock: hold it, step it
            # forward a little or a lot, roll it back a
            # little, or reset it towards zero.
            roll = rng.random()
            if roll < 0.35:
                pass  # same tick
            elif roll < 0.60:
                cell[0] += rng.randrange(1, 6)
            elif roll < 0.70:
                cell[0] += rng.randrange(50, 501)
            elif roll < 0.90:
                cell[0] = max(0, cell[0] - rng.randrange(1, 21))
            else:
                cell[0] = rng.randrange(0, cell[0] + 1)
            logical_before = oracle.s["timestamp"]
            if logical_before is None or cell[0] > logical_before:
                ahead += 1
            elif cell[0] == logical_before:
                same_tick += 1
            else:
                behind += 1
            result = generator.next_id()
            expected, did_borrow = oracle.next_id(cell[0])
            borrowed += did_borrow
            generations += 1
            assert result == expected
            # Strict monotonicity and uniqueness, checked
            # directly and not only through the oracle.
            assert previous is None or result > previous
            assert result not in seen
            seen.add(result)
            previous = result
            assert generator.decode(result)[1] == node_id
            assert generator.snapshot() == oracle.snapshot()
    assert generations == 12_000
    # The random walk really exercised every arm: readings
    # ahead of, on, and behind the logical timestamp, and
    # counter overflows borrowing the next logical tick.
    assert ahead > 500
    assert same_tick > 250
    assert behind > 5_000
    assert borrowed > 1_000


class RawTimestampGenerator(MonotonicIdGenerator):
    """A deliberately broken generator: the ID is the raw
    clock reading plus a per-tick counter, with no memory
    of the last logical timestamp -- the naive snowflake
    that repeats and goes backwards when the clock rolls
    back."""

    @ensures(lambda self, result, old: _next_ok(self, result, old))
    def next_id(self):
        reading = self._clock()
        if reading == self._last_timestamp:
            counter = self._counter + 1
        else:
            counter = 0
        self._last_timestamp = reading
        self._counter = counter
        self._last_id = _encode(self, reading, counter)
        self._issued_total += 1
        self._last_clock_reading = reading
        return self._last_id


def test_raw_timestamp_rollback_caught_by_next_id_clause():
    cell = [1000]
    generator = RawTimestampGenerator(9, cell_clock(cell))
    assert generator.decode(generator.next_id()) == (1000, 9, 0)
    cell[0] = 100
    # The clause requires the logical timestamp to hold at
    # 1000 and the counter to increment; the broken
    # generator follows the clock down to a smaller ID.
    with pytest.raises(ContractViolation) as excinfo:
        generator.next_id()
    assert excinfo.value.clause == "ensures"
    assert "next_id" in excinfo.value.function


class WrappingCounterGenerator(MonotonicIdGenerator):
    """A deliberately broken generator: it absorbs clock
    rollback like the real one, but the per-tick counter
    wraps modulo its capacity instead of borrowing the
    next logical tick, so the (capacity + 1)-th ID in one
    tick repeats the first."""

    @ensures(lambda self, result, old: _next_ok(self, result, old))
    def next_id(self):
        reading = self._clock()
        if self._last_timestamp is None or reading > self._last_timestamp:
            timestamp, counter = reading, 0
        else:
            timestamp = self._last_timestamp
            counter = (self._counter + 1) % (1 << self._counter_bits)
        self._last_timestamp = timestamp
        self._counter = counter
        self._last_id = _encode(self, timestamp, counter)
        self._issued_total += 1
        self._last_clock_reading = reading
        return self._last_id


def test_wrapping_counter_caught_by_next_id_clause():
    generator = WrappingCounterGenerator(
        3, cell_clock([10]), counter_bits=2, node_bits=2
    )
    for _ in range(4):
        generator.next_id()
    # The clause requires borrowing tick 11 at counter 0;
    # the broken generator wraps to (10, 3, 0), a repeat of
    # its first ID.
    with pytest.raises(ContractViolation) as excinfo:
        generator.next_id()
    assert excinfo.value.clause == "ensures"
    assert "next_id" in excinfo.value.function


def test_monotonic_id_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "monotonic_id.py")
    assert passed, report
    assert report.count("PASS  example_") == 8
