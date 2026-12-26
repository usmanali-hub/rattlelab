"""Runtime mirror of projects/debouncer.

The Rattle project's contract: a trailing-edge debouncer
with a fixed quiet period, on an integer logical clock that
only moves forward. `signal(value)` makes value the pending
value and sets its deadline to now + quiet, superseding any
value already pending — the superseded value is dropped,
counted, and never emitted, and the quiet period restarts
from the latest signal, so a stream of signals arriving
inside the quiet period postpones emission indefinitely.
`advance(delta)` moves the clock forward and emits the
pending value exactly when the clock reaches or passes its
deadline: one tick before the deadline nothing emits, at
the deadline tick the latest signalled value emits, and it
emits exactly once however far the clock jumps. `flush()`
emits the pending value immediately, quiet period or not;
`cancel()` drops it without emitting. Both return None and
change nothing when nothing is pending. At all times a
pending value's deadline lies in (now, now + quiet], and
the lifetime accounts balance: signals == emitted +
superseded + cancelled + (1 if a value is pending else 0),
so every signalled value is accounted for exactly once.
This module states the same contract with contractcheck
decorators, in terms of the debouncer's model, and checks
it at run time. One honest difference: Python integers are
unbounded, while the Rattle program's clock, deadline, and
counters are u64, so its operations carry requires clauses
that they do not overflow. Runtime checking covers the
executions tried; the Rattle proof would cover all inputs.

Run the checker:  python -m contractcheck check demos/debouncer.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ContractViolation, ensures, requires

U64_MAX = 2**64 - 1


def _model(debouncer):
    """The debouncer's model — the contract's vocabulary:
    (now, pending_value, deadline, signals, emitted,
    superseded, cancelled). pending_value and deadline are
    None together or set together; values are u64, so None
    can never be mistaken for a signalled value. The quiet
    period is fixed and checked separately."""
    return (
        debouncer._now,
        debouncer._pending_value,
        debouncer._deadline,
        debouncer._signals_total,
        debouncer._emitted_total,
        debouncer._superseded_total,
        debouncer._cancelled_total,
    )


def _well_formed(model, quiet):
    """The invariant every state must satisfy, whatever path
    reached it: the quiet period is positive; a pending
    value's deadline is still ahead of the clock (advance
    emits at the deadline, so a due value is never left
    pending) and no more than one quiet period out (it was
    set by a signal at or before now); and the accounts
    balance — every signalled value has been emitted,
    superseded, cancelled, or is the one pending value."""
    now, pending, deadline, signals, emitted, superseded, cancelled = model
    return (
        quiet >= 1
        and now >= 0
        and (pending is None) == (deadline is None)
        and (pending is None or now < deadline <= now + quiet)
        and signals >= 0
        and emitted >= 0
        and superseded >= 0
        and cancelled >= 0
        and signals
        == emitted + superseded + cancelled + (0 if pending is None else 1)
    )


def _signal_ok(debouncer, value, result, old):
    now, pending, deadline, signals, emitted, superseded, cancelled = _model(
        old.self
    )
    # The new value replaces any pending one and the quiet
    # period restarts from this signal: the deadline is
    # now + quiet whatever was pending before. A replaced
    # value is counted superseded and will never emit.
    expected_deadline = now + old.self._quiet
    expected = (
        now,
        value,
        expected_deadline,
        signals + 1,
        emitted,
        superseded + (0 if pending is None else 1),
        cancelled,
    )
    return (
        result == expected_deadline
        and _model(debouncer) == expected
        and debouncer._quiet == old.self._quiet
        and _well_formed(_model(debouncer), debouncer._quiet)
    )


def _advance_ok(debouncer, delta, result, old):
    now, pending, deadline, signals, emitted, superseded, cancelled = _model(
        old.self
    )
    new_now = now + delta
    if pending is not None and deadline <= new_now:
        # The quiet period has fully elapsed: the latest
        # signalled value emits, exactly once, and nothing
        # is pending afterwards however far the clock jumped.
        expected_result = pending
        expected = (
            new_now,
            None,
            None,
            signals,
            emitted + 1,
            superseded,
            cancelled,
        )
    else:
        # Not due yet (or nothing pending): nothing emits and
        # the pending value and its deadline are untouched.
        # One tick before the deadline is still not due.
        expected_result = None
        expected = (
            new_now,
            pending,
            deadline,
            signals,
            emitted,
            superseded,
            cancelled,
        )
    return (
        result == expected_result
        and _model(debouncer) == expected
        and debouncer._quiet == old.self._quiet
        and _well_formed(_model(debouncer), debouncer._quiet)
    )


def _flush_ok(debouncer, result, old):
    now, pending, deadline, signals, emitted, superseded, cancelled = _model(
        old.self
    )
    if pending is not None:
        # Emit now, quiet period or not; the clock does not
        # move and nothing is pending afterwards.
        expected_result = pending
        expected = (now, None, None, signals, emitted + 1, superseded, cancelled)
    else:
        # Nothing to flush: None, and nothing changes.
        expected_result = None
        expected = _model(old.self)
    return (
        result == expected_result
        and _model(debouncer) == expected
        and debouncer._quiet == old.self._quiet
        and _well_formed(_model(debouncer), debouncer._quiet)
    )


def _cancel_ok(debouncer, result, old):
    now, pending, deadline, signals, emitted, superseded, cancelled = _model(
        old.self
    )
    if pending is not None:
        # Dropped without emitting, and counted cancelled so
        # the accounts still balance; the clock does not move.
        expected_result = pending
        expected = (now, None, None, signals, emitted, superseded, cancelled + 1)
    else:
        expected_result = None
        expected = _model(old.self)
    return (
        result == expected_result
        and _model(debouncer) == expected
        and debouncer._quiet == old.self._quiet
        and _well_formed(_model(debouncer), debouncer._quiet)
    )


def _pending_ok(debouncer, result, old):
    # Asking what is pending answers from the model and
    # changes nothing — in particular it never emits early.
    return result == _model(old.self)[1] and _model(debouncer) == _model(old.self)


class Debouncer:
    """A trailing-edge debouncer with a fixed quiet period.

    quiet: ticks of silence required before the pending
        value emits, at least 1. Never changes.
    signal(value): make value pending, deadline now + quiet,
        superseding any pending value; returns the deadline.
    advance(delta): move the logical clock forward; emit and
        return the pending value iff its deadline has been
        reached, else return None.
    flush(): emit the pending value immediately, or None.
    cancel(): drop the pending value without emitting, or
        None when nothing is pending.
    pending(): the pending value, or None; changes nothing.
    """

    def __init__(self, quiet):
        if quiet < 1:
            raise ValueError("quiet period must be at least 1")
        self._quiet = quiet
        self._now = 0
        self._pending_value = None
        self._deadline = None
        self._signals_total = 0
        self._emitted_total = 0
        self._superseded_total = 0
        self._cancelled_total = 0

    @requires(lambda self, value: 0 <= value <= U64_MAX)
    @ensures(lambda self, value, result, old: _signal_ok(self, value, result, old))
    def signal(self, value):
        """Make value the pending value, restarting the quiet
        period from now; return its deadline. Any value
        already pending is superseded: dropped, counted, and
        never emitted."""
        if self._pending_value is not None:
            self._superseded_total += 1
        self._pending_value = value
        self._deadline = self._now + self._quiet
        self._signals_total += 1
        return self._deadline

    @requires(lambda self, delta: 0 <= delta <= U64_MAX)
    @ensures(lambda self, delta, result, old: _advance_ok(self, delta, result, old))
    def advance(self, delta):
        """Move the clock forward by delta ticks. If a value
        is pending and its deadline has been reached, emit
        and return it; otherwise return None and leave the
        pending value and deadline untouched."""
        self._now += delta
        if self._pending_value is not None and self._deadline <= self._now:
            value = self._pending_value
            self._pending_value = None
            self._deadline = None
            self._emitted_total += 1
            return value
        return None

    @ensures(lambda self, result, old: _flush_ok(self, result, old))
    def flush(self):
        """Emit the pending value now, without waiting for
        the quiet period; return it, or None if nothing is
        pending. The clock does not move."""
        if self._pending_value is None:
            return None
        value = self._pending_value
        self._pending_value = None
        self._deadline = None
        self._emitted_total += 1
        return value

    @ensures(lambda self, result, old: _cancel_ok(self, result, old))
    def cancel(self):
        """Drop the pending value without emitting it; return
        the dropped value, or None if nothing is pending.
        The clock does not move."""
        if self._pending_value is None:
            return None
        value = self._pending_value
        self._pending_value = None
        self._deadline = None
        self._cancelled_total += 1
        return value

    @ensures(lambda self, result, old: _pending_ok(self, result, old))
    def pending(self):
        """The pending value, or None. Asking changes nothing
        and never emits early."""
        return self._pending_value

    def snapshot(self):
        """The model tuple: (now, pending_value, deadline,
        signals, emitted, superseded, cancelled). Asking
        changes nothing."""
        return _model(self)

    def now(self):
        return self._now

    def deadline(self):
        return self._deadline

    def quiet(self):
        return self._quiet


def example_emits_at_the_deadline_tick_not_before():
    debouncer = Debouncer(3)
    deadline = debouncer.signal(10)
    early = debouncer.advance(2)
    # One tick before the deadline nothing has emitted and
    # the value is still pending; at the deadline tick it
    # emits, and only once.
    at_deadline = debouncer.advance(1)
    again = debouncer.advance(5)
    return (
        deadline == 3
        and early is None
        and at_deadline == 10
        and again is None
        and debouncer.snapshot() == (8, None, None, 1, 1, 0, 0)
    )


def example_signal_supersedes_and_restarts_the_quiet_period():
    debouncer = Debouncer(3)
    debouncer.signal(10)
    debouncer.advance(2)
    # Signalling again inside the quiet period drops 10,
    # which never emits, and restarts the period: the new
    # deadline is 2 + 3, not the original 3.
    deadline = debouncer.signal(20)
    at_old_deadline = debouncer.advance(1)
    before_new_deadline = debouncer.advance(1)
    at_new_deadline = debouncer.advance(1)
    return (
        deadline == 5
        and at_old_deadline is None
        and before_new_deadline is None
        and at_new_deadline == 20
        and debouncer.snapshot() == (5, None, None, 2, 1, 1, 0)
    )


def example_continuous_signals_postpone_emission():
    debouncer = Debouncer(3)
    emitted = []
    # A signal every two ticks, inside the quiet period of
    # three: emission is postponed at every step and only
    # the last value can ever emit.
    for value in (1, 2, 3, 4, 5):
        debouncer.signal(value)
        emitted.append(debouncer.advance(2))
    final = debouncer.advance(1)
    return (
        emitted == [None] * 5
        and final == 5
        and debouncer.snapshot() == (11, None, None, 5, 1, 4, 0)
    )


def example_flush_emits_immediately_and_only_once():
    debouncer = Debouncer(10)
    debouncer.signal(7)
    debouncer.advance(1)
    flushed = debouncer.flush()
    # Nothing is left to emit at the original deadline, and
    # flushing an idle debouncer is a no-op returning None.
    at_deadline = debouncer.advance(9)
    idle_flush = debouncer.flush()
    return (
        flushed == 7
        and at_deadline is None
        and idle_flush is None
        and debouncer.snapshot() == (10, None, None, 1, 1, 0, 0)
    )


def example_cancel_drops_pending_and_nothing_emits_later():
    debouncer = Debouncer(2)
    debouncer.signal(9)
    cancelled = debouncer.cancel()
    later = debouncer.advance(10)
    idle_cancel = debouncer.cancel()
    return (
        cancelled == 9
        and later is None
        and idle_cancel is None
        and debouncer.snapshot() == (10, None, None, 1, 0, 0, 1)
    )


def example_nothing_pending_emits_nothing():
    debouncer = Debouncer(2)
    results = (
        debouncer.advance(5),
        debouncer.flush(),
        debouncer.cancel(),
        debouncer.pending(),
    )
    return results == (None, None, None, None) and debouncer.snapshot() == (
        5,
        None,
        None,
        0,
        0,
        0,
        0,
    )


def example_jump_past_deadline_emits_once_and_accounts_balance():
    debouncer = Debouncer(4)
    debouncer.signal(1)
    debouncer.signal(2)
    # A jump far past the deadline emits the pending value
    # exactly once, not once per quiet period jumped over.
    emitted = debouncer.advance(100)
    again = debouncer.advance(100)
    debouncer.signal(3)
    debouncer.cancel()
    now, pending, deadline, signals, emitted_total, superseded, cancelled = (
        debouncer.snapshot()
    )
    return (
        emitted == 2
        and again is None
        and pending is None
        and signals == emitted_total + superseded + cancelled
        and debouncer.snapshot() == (200, None, None, 3, 1, 1, 1)
    )


def example_invalid_inputs_rejected_and_change_nothing():
    debouncer = Debouncer(2)
    debouncer.signal(5)
    before = debouncer.snapshot()
    for operation in (
        lambda: debouncer.signal(-1),
        lambda: debouncer.signal(U64_MAX + 1),
        lambda: debouncer.advance(-1),
    ):
        try:
            operation()
        except ContractViolation:
            continue
        return False
    return debouncer.snapshot() == before and debouncer.pending() == 5
