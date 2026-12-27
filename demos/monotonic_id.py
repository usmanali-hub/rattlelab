"""Runtime mirror of projects/monotonic-id.

The Rattle project's contract: a snowflake-style ID
generator whose IDs strictly increase no matter what the
clock does. Each ID packs a logical timestamp, a fixed
node/worker id, and a per-tick counter into 64 bits
(default layout: 41 timestamp bits, 10 node bits, 12
counter bits, plus the unused sign bit). The clock is
injected -- a callable returning an integer tick, for
example milliseconds since a chosen epoch -- so tests can
move it forward, hold it still, and roll it backwards.

`next_id()` reads the clock once. If the reading is ahead
of the last logical timestamp, the ID uses the reading
with counter 0. If the reading is the same tick or behind
it -- a stalled or rolled-back clock -- the ID keeps the
last logical timestamp and increments the counter, so a
rollback can never yield a smaller or repeated ID. If the
counter would overflow within one logical tick, the
generator borrows the next logical tick (timestamp + 1,
counter 0) instead of wrapping the counter or repeating:
it advances logically rather than waiting, so the decoded
timestamp can run ahead of the wall clock under sustained
overflow or a long rollback. Every returned ID is greater
than every ID returned before it, IDs are unique, the
node bits are preserved in every encoding, and
`decode(encode(timestamp, counter))` round-trips
(timestamp, node, counter). This module states the same
contract with contractcheck decorators, in terms of the
generator's model, and checks it at run time. One honest
difference: the Python demo allows narrower node/counter
widths so overflow is reachable in a handful of IDs in
tests, while the Rattle program fixes the 41/10/12 layout;
the default widths here are exactly the Rattle layout.
Runtime checking covers the executions tried; the Rattle
proof would cover all inputs.

Run the checker:  python -m contractcheck check demos/monotonic_id.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ContractViolation, ensures, requires

U64_MAX = 2**64 - 1


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _model(generator):
    """The generator's model -- the contract's vocabulary:
    (last_timestamp, counter, last_id, issued_total,
    last_clock_reading). last_timestamp, last_id, and
    last_clock_reading are None before the first ID; the
    counter is the counter field of the last ID issued.
    The node id and field widths are fixed and checked
    separately."""
    return (
        generator._last_timestamp,
        generator._counter,
        generator._last_id,
        generator._issued_total,
        generator._last_clock_reading,
    )


def _encode(generator, timestamp, counter):
    return (
        (timestamp << (generator._node_bits + generator._counter_bits))
        | (generator._node_id << generator._counter_bits)
        | counter
    )


def _decode(generator, id_value):
    counter = id_value & ((1 << generator._counter_bits) - 1)
    node = (id_value >> generator._counter_bits) & (
        (1 << generator._node_bits) - 1
    )
    timestamp = id_value >> (generator._node_bits + generator._counter_bits)
    return (timestamp, node, counter)


def _well_formed(model, generator):
    """The invariant every state must satisfy, whatever path
    reached it: the node id fits its field, the counter
    fits its field, nothing issued means no last ID, and
    once IDs exist the last ID decodes to exactly the
    model's (timestamp, node, counter) with the logical
    timestamp never behind the last clock reading -- a
    rollback is absorbed by the counter, never by going
    backwards."""
    last_timestamp, counter, last_id, issued, reading = model
    if not (
        0 <= generator._node_id < (1 << generator._node_bits)
        and 0 <= counter < (1 << generator._counter_bits)
        and issued >= 0
    ):
        return False
    if issued == 0:
        return last_timestamp is None and last_id is None and reading is None
    return (
        last_timestamp is not None
        and last_id is not None
        and reading is not None
        and 0 <= reading < (1 << generator._timestamp_bits)
        and reading <= last_timestamp < (1 << generator._timestamp_bits)
        and 0 <= last_id < (1 << 63)
        and _decode(generator, last_id)
        == (last_timestamp, generator._node_id, counter)
    )


def _next_transition(old_model, reading, counter_bits):
    """The one allowed step, from the plain-English clauses:
    a reading ahead of the last logical timestamp starts
    that tick at counter 0; a reading on or behind it --
    same tick or clock rollback -- keeps the logical
    timestamp and increments the counter; a counter that
    would overflow borrows the next logical tick at
    counter 0 rather than wrapping or repeating."""
    last_timestamp, counter, _last_id, _issued, _reading = old_model
    if last_timestamp is None or reading > last_timestamp:
        return (reading, 0)
    if counter + 1 < (1 << counter_bits):
        return (last_timestamp, counter + 1)
    return (last_timestamp + 1, 0)


def _next_ok(generator, result, old):
    old_model = _model(old.self)
    reading = generator._last_clock_reading
    if not _is_int(reading):
        return False
    timestamp, counter = _next_transition(
        old_model, reading, generator._counter_bits
    )
    expected = (
        timestamp,
        counter,
        _encode(generator, timestamp, counter),
        old_model[3] + 1,
        reading,
    )
    return (
        result == expected[2]
        and _model(generator) == expected
        # Strictly greater than every ID before it: greater
        # than the last one is enough, by induction, and it
        # is the clause a rollback or a wrapping counter
        # breaks first.
        and (old_model[2] is None or result > old_model[2])
        and _decode(generator, result)
        == (timestamp, generator._node_id, counter)
        and generator._node_id == old.self._node_id
        and generator._counter_bits == old.self._counter_bits
        and generator._node_bits == old.self._node_bits
        and _well_formed(_model(generator), generator)
    )


def _encode_ok(generator, timestamp, counter, result, old):
    return (
        result == _encode(generator, timestamp, counter)
        and _decode(generator, result)
        == (timestamp, generator._node_id, counter)
        and 0 <= result < (1 << 63)
        and _model(generator) == _model(old.self)
    )


def _decode_ok(generator, id_value, result, old):
    timestamp, node, counter = result
    return (
        result == _decode(generator, id_value)
        and 0 <= timestamp < (1 << generator._timestamp_bits)
        and 0 <= node < (1 << generator._node_bits)
        and 0 <= counter < (1 << generator._counter_bits)
        # Round-trip: re-encoding the decoded fields with
        # the decoded node reproduces the ID exactly. (The
        # instance encode() uses this generator's node, so
        # the round-trip here is stated field by field.)
        and (
            (timestamp << (generator._node_bits + generator._counter_bits))
            | (node << generator._counter_bits)
            | counter
        )
        == id_value
        and _model(generator) == _model(old.self)
    )


def _last_id_ok(generator, result, old):
    return result == _model(old.self)[2] and _model(generator) == _model(
        old.self
    )


def _issued_ok(generator, result, old):
    return result == _model(old.self)[3] and _model(generator) == _model(
        old.self
    )


class MonotonicIdGenerator:
    """A strictly increasing snowflake-style ID generator.

    node_id: this worker's id, preserved in every ID;
        must fit node_bits. Two generators that share a
        node id are not coordinated and can collide --
        uniqueness across workers rests on distinct nodes.
    clock: injected callable returning an integer tick
        (for example milliseconds since a chosen epoch),
        read once per next_id(). It may stall or go
        backwards; the IDs still strictly increase.
    counter_bits / node_bits: field widths. The defaults
        (12 and 10, with 41 timestamp bits) are the Rattle
        layout; narrower widths exist so tests can reach
        counter overflow in a handful of IDs.
    next_id(): the next ID, greater than every ID this
        generator has returned before.
    encode(timestamp, counter): pack fields with this
        generator's node id. decode(id): unpack
        (timestamp, node, counter). Neither changes state.
    """

    def __init__(self, node_id, clock, counter_bits=12, node_bits=10):
        if not _is_int(counter_bits) or counter_bits < 1:
            raise ValueError("counter_bits must be a positive integer")
        if not _is_int(node_bits) or node_bits < 1:
            raise ValueError("node_bits must be a positive integer")
        if counter_bits + node_bits >= 63:
            raise ValueError(
                "counter_bits + node_bits must leave at least "
                "one timestamp bit below the sign bit"
            )
        if not _is_int(node_id) or not 0 <= node_id < (1 << node_bits):
            raise ValueError(
                f"node_id must fit in {node_bits} bits: "
                f"0 <= node_id < {1 << node_bits}"
            )
        if not callable(clock):
            raise ValueError("clock must be a callable returning a tick")
        self._node_id = node_id
        self._clock = clock
        self._counter_bits = counter_bits
        self._node_bits = node_bits
        self._timestamp_bits = 63 - node_bits - counter_bits
        self._last_timestamp = None
        self._counter = 0
        self._last_id = None
        self._issued_total = 0
        self._last_clock_reading = None

    @ensures(lambda self, result, old: _next_ok(self, result, old))
    def next_id(self):
        """Return the next ID: strictly greater than every
        ID returned before, whatever the clock did. A
        reading ahead of the last logical timestamp starts
        that tick at counter 0; a same-tick or rolled-back
        reading keeps the logical timestamp and increments
        the counter; counter overflow borrows the next
        logical tick instead of wrapping. An out-of-range
        clock reading raises ValueError and changes
        nothing; exhausting the timestamp field raises
        OverflowError and changes nothing."""
        reading = self._clock()
        if not _is_int(reading) or not 0 <= reading < (
            1 << self._timestamp_bits
        ):
            raise ValueError(
                "clock must return an integer tick in "
                f"[0, {1 << self._timestamp_bits}), got {reading!r}"
            )
        timestamp, counter = _next_transition(
            _model(self), reading, self._counter_bits
        )
        if timestamp >= (1 << self._timestamp_bits):
            raise OverflowError(
                "timestamp field exhausted: borrowing the next "
                "logical tick would overflow the ID layout"
            )
        self._last_timestamp = timestamp
        self._counter = counter
        self._last_id = _encode(self, timestamp, counter)
        self._issued_total += 1
        self._last_clock_reading = reading
        return self._last_id

    @requires(
        lambda self, timestamp, counter: _is_int(timestamp)
        and _is_int(counter)
        and 0 <= timestamp < (1 << self._timestamp_bits)
        and 0 <= counter < (1 << self._counter_bits)
    )
    @ensures(
        lambda self, timestamp, counter, result, old: _encode_ok(
            self, timestamp, counter, result, old
        )
    )
    def encode(self, timestamp, counter):
        """Pack (timestamp, this node, counter) into an ID.
        Pure: asking changes nothing, and decode of the
        result returns exactly these fields."""
        return _encode(self, timestamp, counter)

    @requires(lambda self, id_value: _is_int(id_value) and 0 <= id_value < (1 << 63))
    @ensures(
        lambda self, id_value, result, old: _decode_ok(
            self, id_value, result, old
        )
    )
    def decode(self, id_value):
        """Unpack an ID into (timestamp, node, counter).
        Pure: asking changes nothing, and re-encoding the
        fields reproduces the ID."""
        return _decode(self, id_value)

    @ensures(lambda self, result, old: _last_id_ok(self, result, old))
    def last_id(self):
        """The last ID issued, or None before the first.
        Asking changes nothing and issues nothing."""
        return self._last_id

    @ensures(lambda self, result, old: _issued_ok(self, result, old))
    def issued_total(self):
        """How many IDs this generator has issued. Asking
        changes nothing."""
        return self._issued_total

    def snapshot(self):
        """The model tuple: (last_timestamp, counter,
        last_id, issued_total, last_clock_reading). Asking
        changes nothing."""
        return _model(self)

    def node_id(self):
        return self._node_id


def _cell_clock(cell):
    return lambda: cell[0]


def example_first_id_decodes_to_clock_node_and_counter_zero():
    cell = [100]
    generator = MonotonicIdGenerator(7, _cell_clock(cell))
    first = generator.next_id()
    return (
        generator.decode(first) == (100, 7, 0)
        and first == generator.encode(100, 0)
        and generator.last_id() == first
        and generator.issued_total() == 1
        and generator.snapshot() == (100, 0, first, 1, 100)
    )


def example_same_tick_increments_counter_and_stays_unique():
    cell = [50]
    generator = MonotonicIdGenerator(3, _cell_clock(cell))
    ids = [generator.next_id() for _ in range(5)]
    return (
        ids == sorted(ids)
        and len(set(ids)) == 5
        and [generator.decode(i)[2] for i in ids] == [0, 1, 2, 3, 4]
        and all(generator.decode(i)[:2] == (50, 3) for i in ids)
    )


def example_clock_forward_resets_counter():
    cell = [10]
    generator = MonotonicIdGenerator(1, _cell_clock(cell))
    generator.next_id()
    generator.next_id()
    cell[0] = 25
    jumped = generator.next_id()
    return generator.decode(jumped) == (25, 1, 0) and generator.snapshot()[
        :2
    ] == (25, 0)


def example_clock_rollback_never_yields_a_smaller_id():
    cell = [1000]
    generator = MonotonicIdGenerator(9, _cell_clock(cell))
    before = [generator.next_id() for _ in range(3)]
    # The clock falls back 900 ticks (NTP correction, VM
    # resume, manual change): IDs keep the logical
    # timestamp and count up from where they were.
    cell[0] = 100
    after = [generator.next_id() for _ in range(3)]
    return (
        min(after) > max(before)
        and len(set(before + after)) == 6
        and [generator.decode(i) for i in after]
        == [(1000, 9, 3), (1000, 9, 4), (1000, 9, 5)]
        and generator.snapshot()[4] == 100
    )


def example_counter_overflow_borrows_the_next_logical_tick():
    cell = [10]
    # Two counter bits: four IDs per tick, so the fifth ID
    # in one tick must borrow tick 11 at counter 0 rather
    # than wrap to a repeat of the first ID.
    generator = MonotonicIdGenerator(
        3, _cell_clock(cell), counter_bits=2, node_bits=2
    )
    ids = [generator.next_id() for _ in range(6)]
    return (
        ids == sorted(ids)
        and len(set(ids)) == 6
        and [generator.decode(i) for i in ids]
        == [
            (10, 3, 0),
            (10, 3, 1),
            (10, 3, 2),
            (10, 3, 3),
            (11, 3, 0),
            (11, 3, 1),
        ]
        # The logical timestamp is now ahead of the clock
        # reading that produced it: borrowed, not waited for.
        and generator.snapshot() == (11, 1, ids[-1], 6, 10)
    )


def example_node_bits_preserved_and_nodes_do_not_collide():
    cell = [77]
    left = MonotonicIdGenerator(5, _cell_clock(cell))
    right = MonotonicIdGenerator(6, _cell_clock(cell))
    left_ids = [left.next_id() for _ in range(4)]
    right_ids = [right.next_id() for _ in range(4)]
    return (
        all(left.decode(i)[1] == 5 for i in left_ids)
        and all(right.decode(i)[1] == 6 for i in right_ids)
        and not set(left_ids) & set(right_ids)
    )


def example_decode_round_trips_at_field_boundaries():
    cell = [0]
    generator = MonotonicIdGenerator(1023, _cell_clock(cell))
    max_timestamp = (1 << 41) - 1
    cases = [(0, 0), (0, 4095), (max_timestamp, 0), (max_timestamp, 4095)]
    return all(
        generator.decode(generator.encode(timestamp, counter))
        == (timestamp, 1023, counter)
        for timestamp, counter in cases
    ) and generator.encode(max_timestamp, 4095) < (1 << 63)


def example_invalid_clock_and_fields_rejected_and_change_nothing():
    cell = [10]
    generator = MonotonicIdGenerator(2, _cell_clock(cell))
    first = generator.next_id()
    before = generator.snapshot()
    cell[0] = -5
    rejected = 0
    for operation in (
        lambda: generator.next_id(),
        lambda: generator.encode(-1, 0),
        lambda: generator.encode(0, 4096),
        lambda: generator.decode(-1),
        lambda: generator.decode(U64_MAX + 1),
    ):
        try:
            operation()
        except (ValueError, ContractViolation):
            rejected += 1
    cell[0] = 10
    # The rejected calls issued nothing: the next good ID
    # is the immediate successor in the same tick.
    second = generator.next_id()
    return (
        rejected == 5
        and before == (10, 0, first, 1, 10)
        and generator.decode(second) == (10, 2, 1)
        and second > first
    )
