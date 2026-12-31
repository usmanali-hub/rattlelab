"""Tests for the sliding-window-counter runtime mirror
(demos/sliding_window_counter.py)."""

import bisect
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from sliding_window_counter import (
    SlidingWindowCounter,
    _count_ok,
    _model,
    _record_at_ok,
)


def _counter(window=10, start=100):
    cell = [start]
    return SlidingWindowCounter(window, lambda: cell[0]), cell


def test_starts_empty_at_first_clock_reading():
    counter, _cell = _counter(window=10, start=100)
    assert counter.window_size() == 10
    assert counter.now() == 100
    assert counter.count() == 0
    assert counter.total_recorded() == 0
    assert _model(counter) == (100, (), 0)


def test_invalid_construction_rejected_not_repaired():
    for window in (0, -1, 2.5, True, "10", None):
        with pytest.raises(ValueError):
            SlidingWindowCounter(window, lambda: 0)
    for clock in (None, 10, "clock"):
        with pytest.raises(ValueError):
            SlidingWindowCounter(10, clock)
    for reading in (1.5, True, "now", None):
        with pytest.raises(ValueError):
            SlidingWindowCounter(10, lambda reading=reading: reading)


def test_left_edge_excluded_right_edge_included():
    counter, cell = _counter(window=10, start=100)
    # Window at now=100 is (90, 100].
    assert counter.record_at(91) is True
    assert counter.record_at(90) is False
    assert counter.record_at(89) is False
    assert counter.record() == 2  # the event at 100 itself
    assert counter.count() == 2
    assert _model(counter) == (100, (91, 100), 2)
    # The same edges seen by advancing: at 101 the window
    # is (91, 101], so the 91 event drops and 100 stays.
    cell[0] = 101
    assert counter.count() == 1
    assert _model(counter) == (101, (100,), 2)


def test_record_increases_count_by_exactly_one():
    counter, cell = _counter(window=5, start=7)
    assert [counter.record() for _ in range(4)] == [1, 2, 3, 4]
    assert counter.total_recorded() == 4
    cell[0] = 9
    assert counter.record() == 5
    assert counter.count() == 5
    assert counter.total_recorded() == 5


def test_record_after_clock_jump_expires_first_then_adds_one():
    counter, cell = _counter(window=10, start=0)
    for tick in (0, 1, 2):
        cell[0] = tick
        counter.record()
    # The clock jumps: at the new reading the old events
    # are gone, and record() is +1 at that reading, not
    # +1 against the stale count of 3.
    cell[0] = 100
    assert counter.count() == 0
    assert counter.record() == 1
    assert counter.total_recorded() == 4


def test_event_expires_exactly_at_t_plus_window():
    counter, cell = _counter(window=10, start=50)
    counter.record()
    cell[0] = 59  # t + window - 1: still counts
    assert counter.count() == 1
    cell[0] = 60  # t + window: on the excluded left edge
    assert counter.count() == 0
    cell[0] = 61
    assert counter.count() == 0
    assert counter.total_recorded() == 1


def test_window_of_one_counts_only_the_current_tick():
    counter, cell = _counter(window=1, start=10)
    assert counter.record() == 1
    assert counter.record() == 2
    # Window (10, 11] at the next tick: both events gone.
    cell[0] = 11
    assert counter.count() == 0
    assert counter.record_at(10) is False
    assert counter.record_at(11) is True
    assert counter.count() == 1


def test_advancing_time_never_increases_count():
    counter, cell = _counter(window=10, start=0)
    for tick in (0, 3, 6, 9):
        cell[0] = tick
        counter.record()
    seen = []
    for tick in (9, 10, 12, 13, 15, 16, 19, 20, 100):
        cell[0] = tick
        seen.append(counter.count())
    assert seen == [4, 3, 3, 2, 2, 1, 0, 0, 0]
    assert seen == sorted(seen, reverse=True)
    assert counter.total_recorded() == 4
    # An unchanged reading changes nothing at all.
    before = _model(counter)
    assert counter.count() == 0
    assert counter.now() == 100
    assert _model(counter) == before


def test_count_never_negative_never_above_total_stored_pruned():
    counter, cell = _counter(window=3, start=0)
    for tick in range(50):
        cell[0] = tick
        counter.record()
        assert 0 <= counter.count() <= counter.total_recorded()
        # Stored timestamps are exactly the in-window ones:
        # memory tracks the window, not the history.
        assert len(_model(counter)[1]) == counter.count() == min(
            tick + 1, 3
        )
    assert counter.total_recorded() == 50


def test_late_event_accepted_expires_by_timestamp_not_arrival():
    counter, cell = _counter(window=10, start=100)
    counter.record()
    assert counter.record_at(95) is True
    assert counter.record_at(98) is True
    # Stored in timestamp order, whatever the arrival order.
    assert _model(counter) == (100, (95, 98, 100), 3)
    assert counter.count() == 3
    # The late 95 expires at 105, ten ticks after its own
    # timestamp, not ten ticks after it arrived.
    cell[0] = 104
    assert counter.count() == 3
    cell[0] = 105
    assert counter.count() == 2
    assert _model(counter) == (105, (98, 100), 3)


def test_too_late_and_future_events_rejected_whole():
    counter, _cell = _counter(window=10, start=100)
    counter.record()
    before = _model(counter)
    for stamp in (90, 89, 0, 101, 10_000):
        assert counter.record_at(stamp) is False
        assert _model(counter) == before
    assert counter.count() == 1
    assert counter.total_recorded() == 1


def test_non_integer_timestamp_raises_and_changes_nothing():
    counter, cell = _counter(window=10, start=100)
    counter.record()
    before = _model(counter)
    # Even with the clock advanced, validation comes first:
    # the new reading is not observed by a rejected call.
    cell[0] = 105
    for bad in (True, 95.0, "95", None):
        with pytest.raises(ValueError):
            counter.record_at(bad)
    assert _model(counter) == before
    assert counter.now() == 105


def test_clock_backwards_rejected_nothing_resurrected():
    counter, cell = _counter(window=10, start=100)
    counter.record()
    cell[0] = 110
    assert counter.count() == 0  # the event expired
    before = _model(counter)
    # Turning the clock back must not bring it back.
    cell[0] = 105
    for operation in (
        counter.count,
        counter.now,
        counter.record,
        lambda: counter.record_at(105),
    ):
        with pytest.raises(ValueError):
            operation()
        assert _model(counter) == before
    # Pure queries still answer while the clock is wrong.
    assert counter.total_recorded() == 1
    assert counter.window_size() == 10
    # Once the clock returns, the counter works again.
    cell[0] = 110
    assert counter.count() == 0
    assert counter.record() == 1


def test_non_integer_clock_reading_raises_and_changes_nothing():
    counter, cell = _counter(window=10, start=100)
    counter.record()
    before = _model(counter)
    cell[0] = "soon"
    with pytest.raises(ValueError):
        counter.count()
    with pytest.raises(ValueError):
        counter.reset()
    assert _model(counter) == before
    cell[0] = 100
    assert counter.count() == 1


def test_pure_queries_do_not_observe_the_clock():
    counter, cell = _counter(window=10, start=100)
    counter.record()
    cell[0] = 500
    # total_recorded and window_size consult no clock, so
    # the stored event is not pruned by asking.
    assert counter.total_recorded() == 1
    assert counter.window_size() == 10
    assert _model(counter) == (100, (100,), 1)
    # count() observes the clock and prunes exactly.
    assert counter.count() == 0
    assert _model(counter) == (500, (), 1)


def test_reset_clears_and_rebaselines_even_backwards():
    counter, cell = _counter(window=10, start=100)
    counter.record()
    counter.record_at(95)
    cell[0] = 40
    with pytest.raises(ValueError):
        counter.count()
    counter.reset()
    assert _model(counter) == (40, (), 0)
    assert counter.count() == 0
    assert counter.record() == 1
    # Replaying the same readings and operations after a
    # reset repeats the same counts.
    def run():
        local_cell = [0]
        local = SlidingWindowCounter(5, lambda: local_cell[0])
        counts = []
        for tick in (0, 1, 4, 5, 9):
            local_cell[0] = tick
            counts.append(local.record())
        return counts

    assert run() == run() == [1, 2, 3, 3, 2]


def test_negative_and_huge_ticks():
    counter, cell = _counter(window=10, start=-100)
    assert counter.record() == 1
    assert counter.record_at(-109) is True
    assert counter.record_at(-110) is False
    cell[0] = -90
    assert counter.count() == 0
    huge, huge_cell = _counter(window=10, start=2**63)
    assert huge.record() == 1
    huge_cell[0] = 2**63 + 9
    assert huge.count() == 1
    huge_cell[0] = 2**63 + 10
    assert huge.count() == 0


class ReferenceSlidingWindowCounter:
    """Independent oracle: the naive definition. Every
    accepted timestamp ever, kept in a plain list, and the
    count found by scanning for (now - window, now]. No
    pruning, no sorting, no shared code with the demo."""

    def __init__(self, window, start):
        self.window = window
        self.now = start
        self.accepted = []

    def count_at(self, now):
        return sum(
            1
            for stamp in self.accepted
            if now - self.window < stamp <= now
        )

    def model_at(self, now):
        return (
            now,
            tuple(
                sorted(
                    stamp
                    for stamp in self.accepted
                    if now - self.window < stamp <= now
                )
            ),
            len(self.accepted),
        )


def test_property_random_operations_match_oracle():
    # Seeded random operations against the naive oracle,
    # model checked after every operation; the
    # contractcheck ensures clause also runs on every
    # call. Windows include 1, starts go negative, and the
    # mix covers records, late/future record_at stamps
    # straddling both edges, clock advances that expire
    # events, backwards-clock attempts, pure queries, and
    # resets (sometimes re-baselining backwards).
    rng = random.Random(20261231)
    operations = 0
    records = late_accepted = late_rejected = 0
    future_rejected = advances = expiry_drops = 0
    backwards_rejected = resets = queries = 0
    max_count = 0
    for _trial in range(50):
        window = rng.randrange(1, 21)
        cell = [rng.randrange(-50, 51)]
        counter = SlidingWindowCounter(window, lambda: cell[0])
        oracle = ReferenceSlidingWindowCounter(window, cell[0])
        for _ in range(250):
            operations += 1
            roll = rng.random()
            if roll < 0.35:
                cell[0] += rng.randrange(0, 3)
                oracle.now = cell[0]
                expected = oracle.count_at(cell[0]) + 1
                assert counter.record() == expected
                oracle.accepted.append(cell[0])
                records += 1
            elif roll < 0.60:
                stamp = cell[0] + rng.randrange(-window - 3, 4)
                oracle.now = cell[0]
                inside = cell[0] - window < stamp <= cell[0]
                assert counter.record_at(stamp) is inside
                if inside:
                    oracle.accepted.append(stamp)
                    late_accepted += 1
                elif stamp > cell[0]:
                    future_rejected += 1
                else:
                    late_rejected += 1
            elif roll < 0.85:
                before = oracle.count_at(cell[0])
                cell[0] += rng.randrange(0, window + 3)
                oracle.now = cell[0]
                result = counter.count()
                assert result == oracle.count_at(cell[0])
                # Advancing time never increases the count.
                assert result <= before
                expiry_drops += before - result
                advances += 1
            elif roll < 0.90:
                # Backwards clock: rejected whole, model
                # unchanged, then the clock is restored.
                saved = cell[0]
                before = _model(counter)
                cell[0] = oracle.now - rng.randrange(1, 6)
                with pytest.raises(ValueError):
                    counter.count()
                assert _model(counter) == before
                cell[0] = saved
                backwards_rejected += 1
            elif roll < 0.95:
                assert counter.total_recorded() == len(
                    oracle.accepted
                )
                assert counter.window_size() == window
                queries += 1
            else:
                if rng.random() < 0.5:
                    cell[0] -= rng.randrange(0, 30)
                counter.reset()
                oracle = ReferenceSlidingWindowCounter(
                    window, cell[0]
                )
                resets += 1
            assert _model(counter) == oracle.model_at(oracle.now)
            assert 0 <= len(_model(counter)[1]) <= len(
                oracle.accepted
            )
            max_count = max(max_count, len(_model(counter)[1]))
    assert operations == 12_500
    # Every path really occurred; the oracle agreement is
    # not a trivial-path artifact.
    assert records > 3_000
    assert late_accepted > 500
    assert late_rejected > 100
    assert future_rejected > 100
    assert advances > 2_000
    assert expiry_drops > 1_000
    assert backwards_rejected > 100
    assert resets > 100
    assert queries > 100
    assert max_count > 10


class LeftEdgeInclusiveCounter(SlidingWindowCounter):
    """A deliberately broken counter: the window is
    [now - window, now], keeping the left edge, so every
    event lives one tick too long and the window spans
    window + 1 ticks of events."""

    @ensures(lambda self, result, old: _count_ok(self, result, old))
    def count(self):
        reading = self._read_clock()
        if reading < self._now:
            raise ValueError("clock went backwards")
        self._now = reading
        # The bug: prune strictly before the left edge
        # instead of at or before it (clauses 1 and 5).
        cutoff = reading - self._window - 1
        self._events = [
            stamp for stamp in self._events if stamp > cutoff
        ]
        return len(self._events)


def test_left_edge_inclusive_caught_by_count_clause():
    cell = [50]
    counter = LeftEdgeInclusiveCounter(10, lambda: cell[0])
    counter.record()
    cell[0] = 59
    assert counter.count() == 1
    cell[0] = 60
    with pytest.raises(ContractViolation) as excinfo:
        counter.count()
    assert excinfo.value.clause == "ensures"
    assert "count" in excinfo.value.function


class NeverExpiresCounter(SlidingWindowCounter):
    """A deliberately broken counter: count() observes the
    clock but never prunes, so the count is the total
    forever and advancing time changes nothing."""

    @ensures(lambda self, result, old: _count_ok(self, result, old))
    def count(self):
        reading = self._read_clock()
        if reading < self._now:
            raise ValueError("clock went backwards")
        self._now = reading
        # The bug: no expiry at all (clauses 4 and 5).
        return len(self._events)


def test_never_expires_caught_by_count_clause():
    cell = [50]
    counter = NeverExpiresCounter(10, lambda: cell[0])
    counter.record()
    cell[0] = 1_000
    with pytest.raises(ContractViolation) as excinfo:
        counter.count()
    assert excinfo.value.clause == "ensures"
    assert "count" in excinfo.value.function


class ResurrectingCounter(SlidingWindowCounter):
    """A deliberately broken counter: record_at accepts
    any past timestamp, however old, so an already-expired
    event is stored and counted until the next prune."""

    @ensures(
        lambda self, timestamp, result, old: _record_at_ok(
            self, timestamp, result, old
        )
    )
    def record_at(self, timestamp):
        now = self._sync()
        if timestamp > now:
            return False
        # The bug: no left-edge check, so a timestamp at or
        # before now - window is accepted (clause 6).
        bisect.insort(self._events, timestamp)
        self._total += 1
        return True


def test_expired_late_event_acceptance_caught_by_record_at_clause():
    cell = [100]
    counter = ResurrectingCounter(10, lambda: cell[0])
    with pytest.raises(ContractViolation) as excinfo:
        counter.record_at(90)
    assert excinfo.value.clause == "ensures"
    assert "record_at" in excinfo.value.function


def test_sliding_window_counter_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(
        root / "demos" / "sliding_window_counter.py"
    )
    assert passed, report
    assert "Contracts registered (7)" in report
    assert report.count("PASS  example_") == 8
