"""Tests for the debouncer runtime mirror
(demos/debouncer.py)."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures, requires
from contractcheck.checker import check

from debouncer import U64_MAX, Debouncer, _advance_ok, _signal_ok


def test_starts_idle_at_zero():
    debouncer = Debouncer(3)
    assert debouncer.snapshot() == (0, None, None, 0, 0, 0, 0)
    assert debouncer.pending() is None
    assert debouncer.now() == 0
    assert debouncer.quiet() == 3


def test_quiet_period_must_be_positive():
    with pytest.raises(ValueError):
        Debouncer(0)
    with pytest.raises(ValueError):
        Debouncer(-2)


def test_emits_at_deadline_tick_not_before():
    debouncer = Debouncer(3)
    assert debouncer.signal(10) == 3
    assert debouncer.advance(2) is None
    assert debouncer.pending() == 10
    assert debouncer.advance(1) == 10
    assert debouncer.pending() is None
    # Emitted exactly once: further advances emit nothing.
    assert debouncer.advance(10) is None
    assert debouncer.snapshot() == (13, None, None, 1, 1, 0, 0)


def test_quiet_period_one_edge():
    debouncer = Debouncer(1)
    assert debouncer.signal(4) == 1
    # advance(0) does not reach the deadline one tick out.
    assert debouncer.advance(0) is None
    assert debouncer.advance(1) == 4
    assert debouncer.snapshot() == (1, None, None, 1, 1, 0, 0)


def test_signal_supersedes_and_restarts_quiet_period():
    debouncer = Debouncer(3)
    debouncer.signal(10)
    debouncer.advance(2)
    # The second signal drops 10 and moves the deadline
    # from 3 to 5; at the old deadline nothing emits.
    assert debouncer.signal(20) == 5
    assert debouncer.advance(1) is None
    assert debouncer.advance(1) is None
    assert debouncer.advance(1) == 20
    assert debouncer.snapshot() == (5, None, None, 2, 1, 1, 0)


def test_continuous_signals_postpone_emission():
    debouncer = Debouncer(3)
    for value in range(1, 21):
        debouncer.signal(value)
        assert debouncer.advance(2) is None
    # Twenty signals, none emitted, nineteen superseded;
    # one more tick of silence emits only the last.
    assert debouncer.advance(1) == 20
    assert debouncer.snapshot() == (41, None, None, 20, 1, 19, 0)


def test_same_value_signalled_twice_still_restarts():
    debouncer = Debouncer(2)
    debouncer.signal(5)
    debouncer.advance(1)
    # Same value, new signal: the first is superseded and
    # the deadline restarts — identity is by signal, not
    # by value.
    assert debouncer.signal(5) == 3
    assert debouncer.advance(1) is None
    assert debouncer.advance(1) == 5
    assert debouncer.snapshot() == (3, None, None, 2, 1, 1, 0)


def test_flush_emits_immediately_and_only_once():
    debouncer = Debouncer(10)
    debouncer.signal(7)
    debouncer.advance(1)
    assert debouncer.flush() == 7
    assert debouncer.now() == 1
    assert debouncer.advance(9) is None
    assert debouncer.flush() is None
    assert debouncer.snapshot() == (10, None, None, 1, 1, 0, 0)


def test_cancel_drops_without_emitting():
    debouncer = Debouncer(2)
    debouncer.signal(9)
    assert debouncer.cancel() == 9
    assert debouncer.now() == 0
    assert debouncer.advance(10) is None
    assert debouncer.cancel() is None
    assert debouncer.snapshot() == (10, None, None, 1, 0, 0, 1)


def test_idle_operations_emit_nothing_and_change_nothing():
    debouncer = Debouncer(2)
    debouncer.advance(5)
    before = debouncer.snapshot()
    assert debouncer.flush() is None
    assert debouncer.cancel() is None
    assert debouncer.pending() is None
    assert debouncer.snapshot() == before


def test_jump_past_deadline_emits_exactly_once():
    debouncer = Debouncer(4)
    debouncer.signal(1)
    debouncer.signal(2)
    assert debouncer.advance(1000) == 2
    assert debouncer.advance(1000) is None
    assert debouncer.snapshot() == (2000, None, None, 2, 1, 1, 0)


def test_signal_after_emission_starts_fresh():
    debouncer = Debouncer(2)
    debouncer.signal(1)
    assert debouncer.advance(2) == 1
    # A signal after emission supersedes nothing and its
    # deadline counts from the current clock.
    assert debouncer.signal(2) == 4
    assert debouncer.advance(1) is None
    assert debouncer.advance(1) == 2
    assert debouncer.snapshot() == (4, None, None, 2, 2, 0, 0)


def test_accounting_identity_across_mixed_operations():
    debouncer = Debouncer(3)
    debouncer.signal(1)
    debouncer.signal(2)
    debouncer.flush()
    debouncer.signal(3)
    debouncer.cancel()
    debouncer.signal(4)
    assert debouncer.advance(3) == 4
    now, pending, deadline, signals, emitted, superseded, cancelled = (
        debouncer.snapshot()
    )
    assert pending is None
    assert signals == emitted + superseded + cancelled
    assert debouncer.snapshot() == (3, None, None, 4, 2, 1, 1)


def test_invalid_inputs_rejected_and_change_nothing():
    debouncer = Debouncer(2)
    debouncer.signal(5)
    before = debouncer.snapshot()
    with pytest.raises(ContractViolation):
        debouncer.signal(-1)
    with pytest.raises(ContractViolation):
        debouncer.signal(U64_MAX + 1)
    with pytest.raises(ContractViolation):
        debouncer.advance(-1)
    assert debouncer.snapshot() == before
    assert debouncer.pending() == 5


def test_queries_change_nothing():
    debouncer = Debouncer(3)
    debouncer.signal(8)
    debouncer.advance(1)
    before = debouncer.snapshot()
    assert debouncer.pending() == 8
    assert debouncer.now() == 1
    assert debouncer.deadline() == 3
    assert debouncer.quiet() == 3
    assert debouncer.snapshot() == before


class ReferenceDebouncer:
    """Independent oracle: the contract as plain dict
    arithmetic, written from the plain-English clauses. No
    shared code with the demo: the pending value is a
    [value, deadline] pair in a dict, and every operation
    is decided by comparing against the dict, not object
    fields."""

    def __init__(self, quiet):
        self.quiet = quiet
        self.s = {
            "now": 0,
            "pending": None,  # [value, deadline] or None
            "signals": 0,
            "emitted": 0,
            "superseded": 0,
            "cancelled": 0,
        }

    def snapshot(self):
        s = self.s
        if s["pending"] is None:
            value, deadline = None, None
        else:
            value, deadline = s["pending"]
        return (
            s["now"],
            value,
            deadline,
            s["signals"],
            s["emitted"],
            s["superseded"],
            s["cancelled"],
        )

    def signal(self, value):
        if self.s["pending"] is not None:
            self.s["superseded"] += 1
        deadline = self.s["now"] + self.quiet
        self.s["pending"] = [value, deadline]
        self.s["signals"] += 1
        return deadline

    def advance(self, delta):
        self.s["now"] += delta
        pending = self.s["pending"]
        if pending is not None and pending[1] <= self.s["now"]:
            self.s["pending"] = None
            self.s["emitted"] += 1
            return pending[0]
        return None

    def flush(self):
        pending = self.s["pending"]
        if pending is None:
            return None
        self.s["pending"] = None
        self.s["emitted"] += 1
        return pending[0]

    def cancel(self):
        pending = self.s["pending"]
        if pending is None:
            return None
        self.s["pending"] = None
        self.s["cancelled"] += 1
        return pending[0]

    def pending(self):
        if self.s["pending"] is None:
            return None
        return self.s["pending"][0]


def test_property_random_sequences_match_oracle():
    rng = random.Random(20261226)
    operations = 0
    signals = superseded = 0
    advance_emitted = advance_quiet = 0
    flush_emitted = flush_idle = 0
    cancelled = cancel_idle = 0
    for _trial in range(200):
        quiet = rng.choice([1, 2, 3, 4, 5])
        debouncer = Debouncer(quiet)
        oracle = ReferenceDebouncer(quiet)
        for _ in range(100):
            operations += 1
            roll = rng.random()
            if roll < 0.40:
                # Values repeat on purpose: superseding is by
                # signal, not by value.
                value = rng.randrange(0, 10)
                was_pending = oracle.pending() is not None
                result = debouncer.signal(value)
                assert result == oracle.signal(value)
                signals += 1
                superseded += was_pending
            elif roll < 0.70:
                # Deltas straddle the deadline: 0, inside the
                # quiet period, exactly to it, and past it.
                delta = rng.randrange(0, quiet + 3)
                result = debouncer.advance(delta)
                assert result == oracle.advance(delta)
                advance_emitted += result is not None
                advance_quiet += result is None
            elif roll < 0.80:
                result = debouncer.flush()
                assert result == oracle.flush()
                flush_emitted += result is not None
                flush_idle += result is None
            elif roll < 0.90:
                result = debouncer.cancel()
                assert result == oracle.cancel()
                cancelled += result is not None
                cancel_idle += result is None
            else:
                assert debouncer.pending() == oracle.pending()
            snapshot = debouncer.snapshot()
            assert snapshot == oracle.snapshot()
            now, pending, deadline, sig, emitted, sup, can = snapshot
            # The invariant, after every single operation.
            assert (pending is None) == (deadline is None)
            if pending is not None:
                assert now < deadline <= now + quiet
            assert sig == emitted + sup + can + (0 if pending is None else 1)
    assert operations == 20_000
    # The random walk really exercised every arm: signals
    # that superseded, emissions at the deadline, quiet
    # advances, flushes and cancels both with a value
    # pending and idle.
    assert signals > 5_000
    assert superseded > 1_000
    assert advance_emitted > 1_000
    assert advance_quiet > 1_000
    assert flush_emitted > 100
    assert flush_idle > 100
    assert cancelled > 100
    assert cancel_idle > 100


class FixedDeadlineDebouncer(Debouncer):
    """A deliberately broken debouncer: signal replaces the
    pending value but keeps the original deadline, so a
    stream of signals emits on the first signal's schedule
    instead of after a full quiet period — the classic
    debounce bug where the timer is not restarted."""

    @requires(lambda self, value: 0 <= value <= U64_MAX)
    @ensures(lambda self, value, result, old: _signal_ok(self, value, result, old))
    def signal(self, value):
        if self._pending_value is not None:
            self._superseded_total += 1
        else:
            self._deadline = self._now + self._quiet
        self._pending_value = value
        self._signals_total += 1
        return self._deadline


def test_unrestarted_deadline_caught_by_signal_clause():
    debouncer = FixedDeadlineDebouncer(3)
    assert debouncer.signal(10) == 3
    debouncer.advance(2)
    # The clause requires the deadline to restart to 5; the
    # broken signal keeps 3, so the value would emit after
    # one tick of silence instead of three.
    with pytest.raises(ContractViolation) as excinfo:
        debouncer.signal(20)
    assert excinfo.value.clause == "ensures"
    assert "signal" in excinfo.value.function


class EarlyEmitDebouncer(Debouncer):
    """A deliberately broken debouncer: advance emits the
    pending value whenever the clock moves, deadline or
    not — no quiet period at all."""

    @requires(lambda self, delta: 0 <= delta <= U64_MAX)
    @ensures(lambda self, delta, result, old: _advance_ok(self, delta, result, old))
    def advance(self, delta):
        self._now += delta
        if self._pending_value is not None:
            value = self._pending_value
            self._pending_value = None
            self._deadline = None
            self._emitted_total += 1
            return value
        return None


def test_early_emission_caught_by_advance_clause():
    debouncer = EarlyEmitDebouncer(3)
    debouncer.signal(10)
    # One tick into a three-tick quiet period nothing may
    # emit; the broken advance emits anyway.
    with pytest.raises(ContractViolation) as excinfo:
        debouncer.advance(1)
    assert excinfo.value.clause == "ensures"
    assert "advance" in excinfo.value.function


def test_debouncer_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "debouncer.py")
    assert passed, report
    assert report.count("PASS  example_") == 8
