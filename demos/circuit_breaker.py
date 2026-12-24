"""Runtime mirror of projects/circuit-breaker.

The Rattle project's contract: a circuit breaker with three
states — closed, open, half-open — and no other transitions.
Closed admits regular calls; a regular success resets the
consecutive-failure count to 0, a regular failure adds one,
and the failure that reaches the threshold opens the circuit
at the current logical time. Open rejects every acquire fast,
changing nothing, until the cooldown has elapsed; the first
acquire at or after `opened_at + cooldown` moves the circuit
to half-open and is admitted as a trial call. Half-open
admits at most `trial_limit` trial calls in the episode; a
trial success closes the circuit and resets the failure
count, a trial failure re-opens it with a fresh cooldown
counted from the failure. Outcomes are recorded against the
kind of call that was admitted ("regular" or "trial"), counts
never go negative, and a straggler outcome — a call admitted
in an earlier state completing after the state moved on —
never moves the state by itself. Time is an integer logical
clock that only moves forward. This module states the same
contract with contractcheck decorators, in terms of the
breaker's model, and checks it at run time. One honest
difference: Python times are unbounded, while the Rattle
program's are u64, so its advance carries a requires clause
that `now + delta` does not overflow. Runtime checking covers
the executions tried; the Rattle proof would cover all inputs.

Run the checker:  python -m contractcheck check demos/circuit_breaker.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ContractViolation, ensures, requires

U64_MAX = 2**64 - 1

CLOSED = "closed"
OPEN = "open"
HALF_OPEN = "half-open"
REGULAR = "regular"
TRIAL = "trial"


def _model(breaker):
    """The breaker's model — the contract's vocabulary:
    (state, consecutive failures, trials used this half-open
    episode, regular calls in flight, trial calls in flight,
    opened_at or None, logical now). Parameters are checked
    separately and never change."""
    return (
        breaker._state,
        breaker._failures,
        breaker._trials_used,
        breaker._regular_in_flight,
        breaker._trial_in_flight,
        breaker._opened_at,
        breaker._now,
    )


def _params(breaker):
    return (
        breaker._failure_threshold,
        breaker._cooldown,
        breaker._trial_limit,
    )


def _well_formed(model, params):
    """The invariant every state must satisfy, whatever path
    reached it: counts never negative, the failure count never
    above the threshold, trials used never above the limit,
    and each state carrying exactly the counts it means."""
    threshold, cooldown, trial_limit = params
    (
        state,
        failures,
        trials_used,
        regular_in_flight,
        trial_in_flight,
        opened_at,
        now,
    ) = model
    if not (
        0 <= failures <= threshold
        and 0 <= trials_used <= trial_limit
        and regular_in_flight >= 0
        and trial_in_flight >= 0
        and now >= 0
    ):
        return False
    if state == CLOSED:
        # Below threshold (reaching it opens), no half-open
        # episode running, nothing to cool down from.
        return (
            failures < threshold
            and trials_used == 0
            and opened_at is None
        )
    if state == OPEN:
        # Opened by the threshold-th failure, episode over,
        # opened_at is when the cooldown started.
        return (
            failures == threshold
            and trials_used == 0
            and opened_at is not None
            and opened_at <= now
        )
    if state == HALF_OPEN:
        # Entered only after the cooldown, at least the trial
        # that entered it has been used, and every trial in
        # flight belongs to this episode.
        return (
            failures == threshold
            and 1 <= trials_used <= trial_limit
            and trial_in_flight <= trials_used
            and opened_at is not None
            and opened_at + cooldown <= now
        )
    return False


def _acquire_ok(breaker, result, old):
    threshold, cooldown, trial_limit = _params(old.self)
    (
        state,
        failures,
        trials_used,
        regular_in_flight,
        trial_in_flight,
        opened_at,
        now,
    ) = _model(old.self)
    if state == CLOSED:
        # Closed admits: a regular call, one more in flight,
        # nothing else moves.
        expected_result = REGULAR
        expected = (
            state,
            failures,
            trials_used,
            regular_in_flight + 1,
            trial_in_flight,
            opened_at,
            now,
        )
    elif state == OPEN and (
        now < opened_at + cooldown or trial_in_flight > 0
    ):
        # Open rejects fast until the cooldown has elapsed —
        # and a new half-open episode does not start while a
        # trial from the previous episode is still outstanding,
        # so a trial outcome in half-open always belongs to the
        # current episode. Rejection changes nothing at all.
        expected_result = None
        expected = _model(old.self)
    elif state == OPEN:
        # Cooldown elapsed: this acquire is the first trial of
        # a new half-open episode.
        expected_result = TRIAL
        expected = (
            HALF_OPEN,
            failures,
            1,
            regular_in_flight,
            trial_in_flight + 1,
            opened_at,
            now,
        )
    elif trials_used < trial_limit:
        # Half-open with trial budget left: one more trial.
        expected_result = TRIAL
        expected = (
            state,
            failures,
            trials_used + 1,
            regular_in_flight,
            trial_in_flight + 1,
            opened_at,
            now,
        )
    else:
        # Half-open trial budget spent: reject, change nothing.
        # Unlimited trials here is the classic broken breaker.
        expected_result = None
        expected = _model(old.self)
    return (
        result == expected_result
        and _model(breaker) == expected
        and _params(breaker) == _params(old.self)
        and _well_formed(_model(breaker), _params(breaker))
    )


def _record_ok(breaker, kind, result, old, succeeded):
    threshold, cooldown, trial_limit = _params(old.self)
    (
        state,
        failures,
        trials_used,
        regular_in_flight,
        trial_in_flight,
        opened_at,
        now,
    ) = _model(old.self)
    # The recorded call leaves flight; counts never go
    # negative because the requires clause only admits
    # recording a kind with a call outstanding.
    if kind == REGULAR:
        regular_in_flight -= 1
    else:
        trial_in_flight -= 1
    if kind == TRIAL and state == HALF_OPEN and succeeded:
        # A trial success closes the circuit: failure count
        # reset, episode over, no cooldown running.
        state, failures, trials_used, opened_at = CLOSED, 0, 0, None
    elif kind == TRIAL and state == HALF_OPEN:
        # A trial failure re-opens it, with a fresh cooldown
        # counted from this failure, not the original opening.
        state, trials_used, opened_at = OPEN, 0, now
    elif kind == REGULAR and state == CLOSED and succeeded:
        # A regular success breaks the failure run.
        failures = 0
    elif kind == REGULAR and state == CLOSED:
        failures += 1
        if failures == threshold:
            # The threshold-th consecutive failure opens the
            # circuit at the current logical time.
            state, opened_at = OPEN, now
    # Every other combination is a straggler: a call admitted
    # in an earlier state completing after the state moved on.
    # It leaves flight and moves nothing — a regular success
    # does not close an open circuit, a regular failure does
    # not restart the cooldown, a trial outcome outside
    # half-open decides nothing.
    expected = (
        state,
        failures,
        trials_used,
        regular_in_flight,
        trial_in_flight,
        opened_at,
        now,
    )
    return (
        result == state
        and _model(breaker) == expected
        and _params(breaker) == _params(old.self)
        and _well_formed(_model(breaker), _params(breaker))
    )


def _success_ok(breaker, kind, result, old):
    return _record_ok(breaker, kind, result, old, succeeded=True)


def _failure_ok(breaker, kind, result, old):
    return _record_ok(breaker, kind, result, old, succeeded=False)


def _advance_ok(breaker, delta, result, old):
    # The clock moves forward by exactly delta and nothing
    # else moves with it: an open circuit whose cooldown the
    # jump passes stays open until the next acquire, which is
    # the acquire that becomes the first trial.
    (
        state,
        failures,
        trials_used,
        regular_in_flight,
        trial_in_flight,
        opened_at,
        now,
    ) = _model(old.self)
    expected = (
        state,
        failures,
        trials_used,
        regular_in_flight,
        trial_in_flight,
        opened_at,
        now + delta,
    )
    return (
        result == now + delta
        and _model(breaker) == expected
        and _params(breaker) == _params(old.self)
        and _well_formed(_model(breaker), _params(breaker))
    )


def _recordable(breaker, kind):
    """Only an admitted call can be recorded, under the kind it
    was admitted as: regular needs a regular call in flight,
    trial needs a trial call in flight."""
    if kind == REGULAR:
        return breaker._regular_in_flight > 0
    if kind == TRIAL:
        return breaker._trial_in_flight > 0
    return False


class CircuitBreaker:
    """A circuit breaker: closed, open, half-open.

    failure_threshold: consecutive regular failures that open
        the circuit, at least 1.
    cooldown: logical ticks an open circuit rejects acquires
        before a trial is allowed, at least 1.
    trial_limit: trial calls admitted per half-open episode,
        at least 1. A trial success closes the circuit; a
        trial failure re-opens it with a fresh cooldown.
    Time is an integer logical clock starting at 0 and moved
    only by advance(). try_acquire() returns "regular",
    "trial", or None (rejected); the caller records the
    outcome under that kind with record_success/record_failure.
    """

    def __init__(self, failure_threshold, cooldown, trial_limit):
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be at least 1")
        if cooldown < 1:
            raise ValueError("cooldown must be at least 1")
        if trial_limit < 1:
            raise ValueError("trial_limit must be at least 1")
        self._failure_threshold = failure_threshold
        self._cooldown = cooldown
        self._trial_limit = trial_limit
        self._state = CLOSED
        self._failures = 0
        self._trials_used = 0
        self._regular_in_flight = 0
        self._trial_in_flight = 0
        self._opened_at = None
        self._now = 0

    @ensures(
        lambda self, result, old: _acquire_ok(self, result, old)
    )
    def try_acquire(self):
        """Ask permission to make a call. Closed admits a
        regular call. Open rejects (None, nothing changes)
        until the cooldown has elapsed, then admits the first
        trial of a half-open episode. Half-open admits trials
        up to the trial limit, then rejects."""
        if self._state == CLOSED:
            self._regular_in_flight += 1
            return REGULAR
        if self._state == OPEN:
            if (
                self._now < self._opened_at + self._cooldown
                or self._trial_in_flight > 0
            ):
                return None
            self._state = HALF_OPEN
            self._trials_used = 1
            self._trial_in_flight += 1
            return TRIAL
        if self._trials_used < self._trial_limit:
            self._trials_used += 1
            self._trial_in_flight += 1
            return TRIAL
        return None

    @requires(lambda self, kind: _recordable(self, kind))
    @ensures(
        lambda self, kind, result, old: _success_ok(
            self, kind, result, old
        )
    )
    def record_success(self, kind):
        """Record that an admitted call of this kind succeeded;
        returns the state after recording. A regular success in
        closed resets the failure count; a trial success in
        half-open closes the circuit; a straggler success
        moves nothing."""
        if kind == REGULAR:
            self._regular_in_flight -= 1
            if self._state == CLOSED:
                self._failures = 0
        else:
            self._trial_in_flight -= 1
            if self._state == HALF_OPEN:
                self._state = CLOSED
                self._failures = 0
                self._trials_used = 0
                self._opened_at = None
        return self._state

    @requires(lambda self, kind: _recordable(self, kind))
    @ensures(
        lambda self, kind, result, old: _failure_ok(
            self, kind, result, old
        )
    )
    def record_failure(self, kind):
        """Record that an admitted call of this kind failed;
        returns the state after recording. A regular failure in
        closed adds to the consecutive count and the
        threshold-th opens the circuit; a trial failure in
        half-open re-opens it with a fresh cooldown; a
        straggler failure moves nothing and restarts nothing."""
        if kind == REGULAR:
            self._regular_in_flight -= 1
            if self._state == CLOSED:
                self._failures += 1
                if self._failures == self._failure_threshold:
                    self._state = OPEN
                    self._opened_at = self._now
        else:
            self._trial_in_flight -= 1
            if self._state == HALF_OPEN:
                self._state = OPEN
                self._trials_used = 0
                self._opened_at = self._now
        return self._state

    @requires(lambda self, delta: 0 <= delta <= U64_MAX)
    @ensures(
        lambda self, delta, result, old: _advance_ok(
            self, delta, result, old
        )
    )
    def advance(self, delta):
        """Move the logical clock forward by delta ticks and
        return the new time. Time never goes backwards; a
        cooldown the jump passes takes effect at the next
        acquire, not by itself."""
        self._now += delta
        return self._now

    def snapshot(self):
        """The model tuple: (state, failures, trials_used,
        regular_in_flight, trial_in_flight, opened_at, now).
        Asking changes nothing."""
        return _model(self)

    def state(self):
        return self._state

    def now(self):
        return self._now


def _open_breaker():
    """A breaker (threshold 2, cooldown 5, trial limit 2) just
    opened at logical time 0, nothing in flight."""
    breaker = CircuitBreaker(2, 5, 2)
    breaker.record_failure(breaker.try_acquire())
    breaker.record_failure(breaker.try_acquire())
    return breaker


def example_closed_admits_and_success_resets_failures():
    breaker = CircuitBreaker(3, 5, 2)
    breaker.record_failure(breaker.try_acquire())
    breaker.record_failure(breaker.try_acquire())
    # Two consecutive failures, then a success: the run is
    # broken, so two more failures still do not open it.
    breaker.record_success(breaker.try_acquire())
    breaker.record_failure(breaker.try_acquire())
    state = breaker.record_failure(breaker.try_acquire())
    return state == CLOSED and breaker.snapshot()[1] == 2


def example_thresholdth_failure_opens():
    breaker = CircuitBreaker(2, 5, 2)
    first = breaker.record_failure(breaker.try_acquire())
    # One failure is below the threshold; the second is the
    # threshold-th and opens the circuit at the current time.
    second = breaker.record_failure(breaker.try_acquire())
    return (
        first == CLOSED
        and second == OPEN
        and breaker.snapshot() == (OPEN, 2, 0, 0, 0, 0, 0)
    )


def example_open_rejects_fast_until_cooldown():
    breaker = _open_breaker()
    rejected_at_open = breaker.try_acquire()
    breaker.advance(4)
    # One tick before opened_at + cooldown: still rejected,
    # and the rejections changed nothing.
    rejected_before = breaker.try_acquire()
    breaker.advance(1)
    # At opened_at + cooldown exactly, the acquire becomes
    # the first trial of a half-open episode.
    trial = breaker.try_acquire()
    return (
        rejected_at_open is None
        and rejected_before is None
        and trial == TRIAL
        and breaker.state() == HALF_OPEN
    )


def example_half_open_trial_limit():
    breaker = _open_breaker()
    breaker.advance(5)
    first = breaker.try_acquire()
    second = breaker.try_acquire()
    # Trial limit is 2 and both trials are still outstanding:
    # a third acquire is rejected and changes nothing.
    third = breaker.try_acquire()
    return (
        first == TRIAL
        and second == TRIAL
        and third is None
        and breaker.snapshot() == (HALF_OPEN, 2, 2, 0, 2, 0, 5)
    )


def example_trial_success_closes():
    breaker = _open_breaker()
    breaker.advance(5)
    state = breaker.record_success(breaker.try_acquire())
    # Closed again, failure count reset, and regular calls
    # are admitted as regular.
    return (
        state == CLOSED
        and breaker.snapshot() == (CLOSED, 0, 0, 0, 0, None, 5)
        and breaker.try_acquire() == REGULAR
    )


def example_trial_failure_reopens_with_fresh_cooldown():
    breaker = _open_breaker()
    breaker.advance(5)
    breaker.advance(3)
    # The trial fails at tick 8: the fresh cooldown runs to
    # tick 13, not to the original opening's tick 5.
    state = breaker.record_failure(breaker.try_acquire())
    breaker.advance(4)
    rejected = breaker.try_acquire()
    breaker.advance(1)
    trial = breaker.try_acquire()
    return (
        state == OPEN
        and rejected is None
        and trial == TRIAL
        and breaker.state() == HALF_OPEN
    )


def example_straggler_outcomes_move_nothing():
    breaker = CircuitBreaker(1, 5, 1)
    straggler = breaker.try_acquire()
    breaker.record_failure(breaker.try_acquire())
    # The circuit is open (threshold 1) with the first regular
    # call still in flight. Its late success does not close
    # the circuit, and the cooldown still runs from tick 0.
    state = breaker.record_success(straggler)
    breaker.advance(5)
    return (
        state == OPEN
        and breaker.try_acquire() == TRIAL
        and breaker.state() == HALF_OPEN
    )


def example_invalid_records_rejected_and_change_nothing():
    breaker = CircuitBreaker(2, 5, 2)
    breaker.record_failure(breaker.try_acquire())
    before = breaker.snapshot()
    for operation in (
        # Nothing in flight: neither kind can be recorded.
        lambda: breaker.record_success(REGULAR),
        lambda: breaker.record_failure(TRIAL),
        lambda: breaker.record_success("bogus"),
        lambda: breaker.advance(-1),
    ):
        try:
            operation()
        except ContractViolation:
            continue
        return False
    return breaker.snapshot() == before
