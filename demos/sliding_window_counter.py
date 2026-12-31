"""Runtime mirror of projects/sliding-window-counter.

The Rattle project's contract: count the events of the
last N time units exactly -- no buckets, no approximation.
Time is an injected clock: a callable returning an integer
tick, read once per operation, never the wall clock. The
window at reading ``now`` is the half-open interval
``(now - N, now]``: an event at ``now`` itself counts, an
event at exactly ``now - N`` does not. Seven clauses state
the contract:

1. Exact window membership: the window size N is an
   integer of at least 1, fixed at construction. After
   every operation the stored timestamps are exactly the
   accepted events with timestamp in (now - N, now], in
   non-decreasing order, and count() is their number. The
   left edge is excluded and the right edge included, so
   the window always spans exactly N ticks of events.
2. Recording at the current time: record() accepts an
   event at the current clock reading and returns the new
   count, which is exactly one more than the count at that
   same reading just before recording. (If the clock
   jumped since the last operation, expiry is applied
   first; the +1 is measured at the new reading, not
   against a stale count.) total_recorded() rises by
   exactly one too.
3. Bounds and accounting: 0 <= count() <=
   total_recorded() at all times. total_recorded() counts
   accepted events since construction or the last reset --
   record() and accepted record_at() calls -- and nothing
   else; a rejected late or future event adds to neither
   count nor total.
4. Advancing time never adds: moving the clock forward
   with no new events never increases the count. After
   the move, count() is exactly the accepted events in
   the new window (now - N, now], total_recorded() is
   unchanged, and an unchanged reading changes nothing.
   Expiry is lazy between operations -- the stored list
   is pruned when an operation next observes the clock --
   but count() observes the clock first, so an expired
   event is never counted.
5. Expiry at exactly t + N: an event recorded at tick t
   counts at every reading now with t <= now < t + N and
   is excluded at now == t + N, where it sits exactly on
   the excluded left edge, and at every reading after.
   One tick before expiry it still counts; there is no
   grace tick and no early drop.
6. Late and out-of-order events: record_at(timestamp)
   accepts the event exactly when now - N < timestamp
   <= now, returning True; the count at that reading and
   the total each rise by exactly one, and the timestamp
   is stored in timestamp order, so arrival order never
   affects the count or the expiry. A timestamp at or
   before now - N is already expired and a timestamp
   after now is in the future; both return False and
   change no event and no total. A non-integer timestamp
   raises ValueError and changes nothing.
7. Clock backwards, queries, and reset: a clock reading
   behind the last observed reading is rejected -- the
   operation raises ValueError and the internal state
   (events, total, last observed reading) is unchanged,
   so no expired event can be resurrected by turning the
   clock back. A non-integer reading is rejected the same
   way. count() and now() observe the clock (and prune);
   total_recorded() and window_size() are pure and never
   consult it. reset() clears the events and the total
   and re-baselines the last observed reading to the
   current reading, even a backwards one -- with the
   history gone there is nothing to resurrect -- while a
   non-integer reading makes reset() raise and change
   nothing. Construction rejects a non-integer window, a
   window below 1, a non-callable clock, and a clock whose
   first reading is not an integer.

This module states the same contract with contractcheck
decorators, in terms of the counter's model -- (now,
stored timestamps, total_recorded) -- and checks it at
run time. Two honest differences from the Rattle program:
the demo injects the clock as a callable and raises on a
backwards or non-integer reading, while the Rattle
program takes the reading as an argument and returns
None for a backwards one; and Python integers are
unbounded, so ticks and window sizes of any magnitude
work here, while the Rattle program carries i64 ticks
bounded so now - N cannot overflow. The contract shape
-- the half-open window, exact expiry, late events
accepted only inside the window, no resurrection -- is
the same in both. Runtime checking covers the executions
tried; the Rattle proof would cover all inputs.

Run the checker:
python -m contractcheck check demos/sliding_window_counter.py
"""

import bisect
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ensures


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _model(counter):
    """The counter's model -- the contract's vocabulary:
    (now, stored timestamps, total_recorded), where now is
    the last observed clock reading. The window size is
    fixed at construction and checked alongside the model,
    since "the window never changes" is a statement about
    it."""
    return (counter._now, tuple(counter._events), counter._total)


def _in_window(events, window, now):
    """The stored events still inside (now - window, now]:
    the left edge is excluded, the right edge included
    (clauses 1 and 5). An event at exactly now - window
    has reached t + window and is gone."""
    return tuple(
        stamp for stamp in events if now - window < stamp <= now
    )


def _well_formed(counter):
    """The invariant every state must satisfy: a window of
    at least 1, stored timestamps sorted and exactly
    inside the window at the last observed reading, and
    the count bounded by the total (clauses 1 and 3)."""
    now, events, total = _model(counter)
    return (
        _is_int(counter._window)
        and counter._window >= 1
        and _is_int(now)
        and _is_int(total)
        and all(_is_int(stamp) for stamp in events)
        and events == tuple(sorted(events))
        and events == _in_window(events, counter._window, now)
        and 0 <= len(events) <= total
    )


def _window_unchanged(counter, old):
    return counter._window == old.self._window


def _synced_events(counter, old):
    """The old stored events as they stand at the counter's
    current reading: expiry applied, nothing added. Every
    operation that observes the clock starts from this
    list, which is why advancing time can only shrink it
    (clause 4)."""
    return _in_window(
        _model(old.self)[1], counter._window, counter._now
    )


def _record_ok(counter, result, old):
    kept = _synced_events(counter, old)
    expected = kept + (counter._now,)
    # The new event sits at the right edge, included, and
    # the count is exactly one more than at the same
    # reading before recording (clauses 1 and 2). A counter
    # that kept the left edge, dropped the new event, or
    # counted the total instead fails this equation.
    return (
        result == len(expected)
        and result == len(kept) + 1
        and _model(counter)
        == (counter._now, expected, _model(old.self)[2] + 1)
        and counter._now >= _model(old.self)[0]
        and 0 <= result <= counter._total
        and _window_unchanged(counter, old)
        and _well_formed(counter)
    )


def _record_at_ok(counter, timestamp, result, old):
    kept = _synced_events(counter, old)
    accepted = counter._now - counter._window < timestamp <= counter._now
    if accepted:
        merged = list(kept)
        bisect.insort(merged, timestamp)
        expected = tuple(merged)
        expected_total = _model(old.self)[2] + 1
    else:
        # Too late (at or before the left edge) or in the
        # future: no event, no total (clause 6).
        expected = kept
        expected_total = _model(old.self)[2]
    return (
        result is accepted
        and _model(counter)
        == (counter._now, expected, expected_total)
        and counter._now >= _model(old.self)[0]
        and _window_unchanged(counter, old)
        and _well_formed(counter)
    )


def _count_ok(counter, result, old):
    kept = _synced_events(counter, old)
    # The count is the in-window events at the observed
    # reading, the stored list is pruned to exactly them,
    # and the total does not move (clauses 1, 3, and 4). A
    # counter that never expires, or keeps the left edge,
    # fails here on the first reading past an expiry.
    return (
        result == len(kept)
        and _model(counter)
        == (counter._now, kept, _model(old.self)[2])
        and counter._now >= _model(old.self)[0]
        and 0 <= result <= counter._total
        and _window_unchanged(counter, old)
        and _well_formed(counter)
    )


def _total_ok(counter, result, old):
    # Pure: asking for the total consults no clock and
    # prunes nothing (clause 7).
    return (
        result == _model(old.self)[2]
        and _model(counter) == _model(old.self)
        and _window_unchanged(counter, old)
    )


def _now_ok(counter, result, old):
    kept = _synced_events(counter, old)
    return (
        result == counter._now
        and result >= _model(old.self)[0]
        and _model(counter)
        == (counter._now, kept, _model(old.self)[2])
        and _window_unchanged(counter, old)
        and _well_formed(counter)
    )


def _window_size_ok(counter, result, old):
    return (
        result == counter._window
        and result >= 1
        and _model(counter) == _model(old.self)
        and _window_unchanged(counter, old)
    )


def _reset_ok(counter, result, old):
    # History cleared and the reading re-baselined, even
    # backwards: with no events stored there is nothing a
    # backwards clock could resurrect (clause 7).
    return (
        result is None
        and _model(counter) == (counter._now, (), 0)
        and _window_unchanged(counter, old)
        and _well_formed(counter)
    )


class SlidingWindowCounter:
    """Exact count of events in the last ``window`` ticks.

    window: the window size N in ticks, an integer of at
        least 1, fixed for the life of the counter.
    clock: injected callable returning the current tick
        as an integer. It is read once at construction and
        once per operation that observes time; it is never
        the wall clock unless the caller passes one.

    The window at reading ``now`` is (now - N, now]: the
    current tick counts, the tick exactly N ago does not.
    record() adds an event at the current reading and
    returns the new count. record_at(timestamp) adds a
    late event only while it is still inside the window.
    A backwards clock reading raises ValueError and
    changes nothing; reset() is the one re-baseline.
    """

    def __init__(self, window, clock):
        if not _is_int(window) or window < 1:
            raise ValueError(
                f"window must be an integer of at least 1, "
                f"got {window!r}"
            )
        if not callable(clock):
            raise ValueError(
                f"clock must be a callable returning a tick, "
                f"got {clock!r}"
            )
        reading = clock()
        if not _is_int(reading):
            raise ValueError(
                f"clock must return an integer tick, "
                f"got {reading!r}"
            )
        self._window = window
        self._clock = clock
        self._now = reading
        self._events = []
        self._total = 0

    def _read_clock(self):
        reading = self._clock()
        if not _is_int(reading):
            raise ValueError(
                f"clock must return an integer tick, "
                f"got {reading!r}"
            )
        return reading

    def _sync(self):
        """Observe the clock: reject a backwards reading
        before touching anything, else move now forward
        and prune exactly the events at or before the new
        left edge. Returns the reading."""
        reading = self._read_clock()
        if reading < self._now:
            raise ValueError(
                f"clock went backwards: reading {reading} is "
                f"behind the last observed reading "
                f"{self._now}; nothing was changed and no "
                f"expired event was resurrected"
            )
        self._now = reading
        cutoff = reading - self._window
        # Events are sorted; everything at or before the
        # cutoff has reached t + window and expired.
        expired = bisect.bisect_right(self._events, cutoff)
        if expired:
            del self._events[:expired]
        return reading

    @ensures(lambda self, result, old: _record_ok(self, result, old))
    def record(self):
        """Record one event at the current clock reading;
        return the new count, exactly one more than the
        count at that same reading before recording."""
        now = self._sync()
        # now is at or after every stored timestamp, so
        # appending keeps the list sorted.
        self._events.append(now)
        self._total += 1
        return len(self._events)

    @ensures(
        lambda self, timestamp, result, old: _record_at_ok(
            self, timestamp, result, old
        )
    )
    def record_at(self, timestamp):
        """Record a late or out-of-order event. Accepted,
        returning True, exactly when the timestamp is
        still inside the window, now - window < timestamp
        <= now. Already-expired and future timestamps
        return False and change no event and no total."""
        if not _is_int(timestamp):
            raise ValueError(
                f"timestamp must be an integer tick, "
                f"got {timestamp!r}"
            )
        now = self._sync()
        if not now - self._window < timestamp <= now:
            return False
        bisect.insort(self._events, timestamp)
        self._total += 1
        return True

    @ensures(lambda self, result, old: _count_ok(self, result, old))
    def count(self):
        """Events inside (now - window, now] at the current
        clock reading. Observes the clock and prunes, so
        an expired event is never counted."""
        self._sync()
        return len(self._events)

    @ensures(lambda self, result, old: _total_ok(self, result, old))
    def total_recorded(self):
        """Accepted events since construction or the last
        reset. Pure: consults no clock."""
        return self._total

    @ensures(lambda self, result, old: _now_ok(self, result, old))
    def now(self):
        """The current clock reading, observed and pruned
        to. Raises ValueError on a backwards reading."""
        return self._sync()

    @ensures(
        lambda self, result, old: _window_size_ok(self, result, old)
    )
    def window_size(self):
        """The fixed window size N. Pure."""
        return self._window

    @ensures(lambda self, result, old: _reset_ok(self, result, old))
    def reset(self):
        """Clear every event and the total, and re-baseline
        the last observed reading to the current clock
        reading, even a backwards one."""
        reading = self._read_clock()
        self._now = reading
        self._events = []
        self._total = 0
        return None


def _cell_clock(cell):
    return lambda: cell[0]


def example_left_edge_excluded_right_edge_included():
    cell = [100]
    counter = SlidingWindowCounter(10, _cell_clock(cell))
    # At now=100 the window is (90, 100]: 91 and 100 are
    # in, 90 sits on the excluded left edge.
    if counter.record_at(91) is not True:
        return False
    if counter.record_at(90) is not False:
        return False
    if counter.record() != 2:
        return False
    return counter.count() == 2 and counter.total_recorded() == 2


def example_record_increases_count_by_exactly_one():
    cell = [7]
    counter = SlidingWindowCounter(5, _cell_clock(cell))
    counts = [counter.record() for _ in range(4)]
    if counts != [1, 2, 3, 4]:
        return False
    # The clock jumps past every event: expiry applies
    # first, then the +1 is measured at the new reading.
    cell[0] = 100
    if counter.count() != 0:
        return False
    return counter.record() == 1 and counter.total_recorded() == 5


def example_advancing_time_never_increases_count():
    cell = [0]
    counter = SlidingWindowCounter(10, _cell_clock(cell))
    for tick in (0, 3, 6, 9):
        cell[0] = tick
        counter.record()
    seen = []
    for tick in (9, 10, 12, 13, 15, 16, 19, 20, 100):
        cell[0] = tick
        seen.append(counter.count())
    # Only ever falling, to zero, total untouched.
    if seen != [4, 3, 3, 2, 2, 1, 0, 0, 0]:
        return False
    return counter.total_recorded() == 4


def example_event_expires_exactly_at_t_plus_window():
    cell = [50]
    counter = SlidingWindowCounter(10, _cell_clock(cell))
    counter.record()
    # One tick before expiry the event still counts.
    cell[0] = 59
    if counter.count() != 1:
        return False
    # At t + window it is on the excluded left edge.
    cell[0] = 60
    return counter.count() == 0 and counter.total_recorded() == 1


def example_late_event_inside_window_accepted_outside_rejected():
    cell = [100]
    counter = SlidingWindowCounter(10, _cell_clock(cell))
    counter.record()
    # Out of order but still inside (90, 100]: accepted,
    # and it expires on its own timestamp, not arrival.
    if counter.record_at(95) is not True:
        return False
    if counter.count() != 2:
        return False
    # Already expired, exactly on the edge, and future:
    # all rejected, total unmoved.
    for stamp in (90, 89, 101):
        if counter.record_at(stamp) is not False:
            return False
    if counter.total_recorded() != 2:
        return False
    # At 105 the late event (95) has expired; the event
    # at 100 has not.
    cell[0] = 105
    return counter.count() == 1


def example_clock_backwards_rejected_reset_rebaselines():
    cell = [100]
    counter = SlidingWindowCounter(10, _cell_clock(cell))
    counter.record()
    cell[0] = 95
    try:
        counter.count()
    except ValueError:
        pass
    else:
        return False
    # The event was not resurrected or dropped, and the
    # counter works again once the clock returns.
    cell[0] = 100
    if counter.count() != 1:
        return False
    # Reset is the one re-baseline: history cleared, a
    # backwards reading becomes the new now.
    cell[0] = 40
    counter.reset()
    return (
        counter.now() == 40
        and counter.count() == 0
        and counter.total_recorded() == 0
        and counter.record() == 1
    )


def example_count_bounded_by_total_and_invalid_rejected():
    cell = [0]
    counter = SlidingWindowCounter(3, _cell_clock(cell))
    for tick in range(10):
        cell[0] = tick
        counter.record()
        if not 0 <= counter.count() <= counter.total_recorded():
            return False
    # Window of 3 at tick 9 holds 7, 8, 9 -- exactly the
    # last 3 ticks, however many came before.
    if counter.count() != 3 or counter.total_recorded() != 10:
        return False
    for window, clock in (
        (0, _cell_clock([0])),
        (-1, _cell_clock([0])),
        (2.5, _cell_clock([0])),
        (True, _cell_clock([0])),
        (3, None),
        (3, _cell_clock(["soon"])),
    ):
        try:
            SlidingWindowCounter(window, clock)
        except ValueError:
            continue
        return False
    return counter.window_size() == 3


def example_random_operations_match_oracle():
    # Independent oracle: every accepted timestamp ever,
    # in a plain list, counted by scanning for the window
    # -- the naive definition, no pruning, no shared code.
    rng = random.Random(20261231)
    for _trial in range(60):
        window = rng.randrange(1, 21)
        cell = [rng.randrange(-50, 51)]
        counter = SlidingWindowCounter(window, _cell_clock(cell))
        accepted = []
        for _ in range(80):
            roll = rng.random()
            if roll < 0.4:
                cell[0] += rng.randrange(0, 4)
                expected = (
                    sum(
                        1
                        for stamp in accepted
                        if cell[0] - window < stamp <= cell[0]
                    )
                    + 1
                )
                if counter.record() != expected:
                    return False
                accepted.append(cell[0])
            elif roll < 0.7:
                stamp = cell[0] + rng.randrange(-window - 3, 4)
                inside = cell[0] - window < stamp <= cell[0]
                if counter.record_at(stamp) is not inside:
                    return False
                if inside:
                    accepted.append(stamp)
            else:
                cell[0] += rng.randrange(0, window + 3)
                expected = sum(
                    1
                    for stamp in accepted
                    if cell[0] - window < stamp <= cell[0]
                )
                if counter.count() != expected:
                    return False
            if counter.total_recorded() != len(accepted):
                return False
    return True
