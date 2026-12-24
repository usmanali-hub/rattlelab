"""Tests for the circuit-breaker runtime mirror
(demos/circuit_breaker.py)."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from circuit_breaker import (
    CLOSED,
    HALF_OPEN,
    OPEN,
    REGULAR,
    TRIAL,
    CircuitBreaker,
    _acquire_ok,
)


def opened(threshold=2, cooldown=5, trial_limit=2):
    """A breaker just opened at logical time 0, nothing in
    flight."""
    breaker = CircuitBreaker(threshold, cooldown, trial_limit)
    for _ in range(threshold):
        breaker.record_failure(breaker.try_acquire())
    assert breaker.state() == OPEN
    return breaker


def test_closed_admits_regular_calls():
    breaker = CircuitBreaker(2, 5, 2)
    assert breaker.try_acquire() == REGULAR
    assert breaker.record_success(REGULAR) == CLOSED
    assert breaker.snapshot() == (CLOSED, 0, 0, 0, 0, None, 0)


def test_success_resets_consecutive_failure_count():
    breaker = CircuitBreaker(3, 5, 2)
    breaker.record_failure(breaker.try_acquire())
    breaker.record_failure(breaker.try_acquire())
    breaker.record_success(breaker.try_acquire())
    # The run restarted at the success: two more failures are
    # still below the threshold of three.
    breaker.record_failure(breaker.try_acquire())
    assert breaker.record_failure(breaker.try_acquire()) == CLOSED
    assert breaker.snapshot()[1] == 2
    assert breaker.record_failure(breaker.try_acquire()) == OPEN


def test_threshold_one_opens_on_first_failure():
    breaker = CircuitBreaker(1, 5, 1)
    assert breaker.record_failure(breaker.try_acquire()) == OPEN
    assert breaker.snapshot() == (OPEN, 1, 0, 0, 0, 0, 0)


def test_open_rejects_fast_and_changes_nothing():
    breaker = opened()
    before = breaker.snapshot()
    for _ in range(10):
        assert breaker.try_acquire() is None
    assert breaker.snapshot() == before


def test_cooldown_boundary_tick_admits_trial():
    breaker = opened()
    breaker.advance(4)
    # opened_at + cooldown is tick 5; tick 4 is one too early.
    assert breaker.try_acquire() is None
    assert breaker.state() == OPEN
    breaker.advance(1)
    assert breaker.try_acquire() == TRIAL
    assert breaker.state() == HALF_OPEN


def test_advance_past_cooldown_does_not_half_open_by_itself():
    breaker = opened()
    breaker.advance(100)
    # Still open until an acquire asks: the acquire is what
    # becomes the first trial.
    assert breaker.state() == OPEN
    assert breaker.try_acquire() == TRIAL
    assert breaker.state() == HALF_OPEN


def test_half_open_admits_at_most_trial_limit_trials():
    breaker = opened(trial_limit=3)
    breaker.advance(5)
    assert [breaker.try_acquire() for _ in range(3)] == [TRIAL] * 3
    before = breaker.snapshot()
    assert breaker.try_acquire() is None
    assert breaker.snapshot() == before
    assert breaker.snapshot()[2] == 3


def test_trial_success_closes_and_resets():
    breaker = opened()
    breaker.advance(5)
    assert breaker.record_success(breaker.try_acquire()) == CLOSED
    assert breaker.snapshot() == (CLOSED, 0, 0, 0, 0, None, 5)
    assert breaker.try_acquire() == REGULAR


def test_trial_failure_reopens_with_fresh_cooldown():
    breaker = opened()
    breaker.advance(8)
    # Trial fails at tick 8, so the new cooldown ends at 13.
    assert breaker.record_failure(breaker.try_acquire()) == OPEN
    assert breaker.snapshot() == (OPEN, 2, 0, 0, 0, 8, 8)
    breaker.advance(4)
    assert breaker.try_acquire() is None
    breaker.advance(1)
    assert breaker.try_acquire() == TRIAL


def test_second_half_open_episode_gets_fresh_trial_budget():
    breaker = opened(trial_limit=1)
    breaker.advance(5)
    breaker.record_failure(breaker.try_acquire())
    breaker.advance(5)
    # A new episode: one trial again, not zero because the
    # first episode spent its budget.
    assert breaker.try_acquire() == TRIAL
    assert breaker.try_acquire() is None
    assert breaker.record_success(TRIAL) == CLOSED


def test_straggler_regular_success_does_not_close_open():
    breaker = CircuitBreaker(1, 5, 1)
    straggler = breaker.try_acquire()
    breaker.record_failure(breaker.try_acquire())
    assert breaker.record_success(straggler) == OPEN
    breaker.advance(5)
    assert breaker.try_acquire() == TRIAL


def test_straggler_regular_failure_does_not_restart_cooldown():
    breaker = CircuitBreaker(1, 5, 1)
    straggler = breaker.try_acquire()
    breaker.record_failure(breaker.try_acquire())
    breaker.advance(4)
    # Late failure at tick 4: the cooldown still ends at
    # tick 5, counted from the opening at tick 0.
    assert breaker.record_failure(straggler) == OPEN
    breaker.advance(1)
    assert breaker.try_acquire() == TRIAL


def test_trial_straggler_after_reopen_decides_nothing():
    breaker = opened(trial_limit=2)
    breaker.advance(5)
    first = breaker.try_acquire()
    second = breaker.try_acquire()
    # One trial fails and re-opens; the other trial is still
    # outstanding, and its late success does not close the
    # re-opened circuit.
    assert breaker.record_failure(first) == OPEN
    assert breaker.record_success(second) == OPEN
    assert breaker.snapshot() == (OPEN, 2, 0, 0, 0, 5, 5)


def test_half_open_waits_for_previous_episode_trials():
    breaker = opened(trial_limit=2)
    breaker.advance(5)
    first = breaker.try_acquire()
    second = breaker.try_acquire()
    breaker.record_failure(first)
    breaker.advance(5)
    # Cooldown over, but a trial from the previous episode is
    # still outstanding: no new episode until it resolves, so
    # its outcome can never be mistaken for a current trial's.
    assert breaker.try_acquire() is None
    breaker.record_success(second)
    assert breaker.try_acquire() == TRIAL
    assert breaker.state() == HALF_OPEN


def test_counts_never_negative_and_invalid_records_rejected():
    breaker = CircuitBreaker(2, 5, 2)
    before = breaker.snapshot()
    with pytest.raises(ContractViolation):
        breaker.record_success(REGULAR)
    with pytest.raises(ContractViolation):
        breaker.record_failure(TRIAL)
    with pytest.raises(ContractViolation):
        breaker.record_success("bogus")
    with pytest.raises(ContractViolation):
        breaker.advance(-1)
    assert breaker.snapshot() == before
    # Recording the same admitted call twice is the second
    # recording having nothing outstanding to record.
    breaker.record_success(breaker.try_acquire())
    with pytest.raises(ContractViolation):
        breaker.record_success(REGULAR)


def test_parameters_must_be_positive():
    with pytest.raises(ValueError):
        CircuitBreaker(0, 5, 2)
    with pytest.raises(ValueError):
        CircuitBreaker(2, 0, 2)
    with pytest.raises(ValueError):
        CircuitBreaker(2, 5, 0)


class ReferenceBreaker:
    """Independent reference model: the contract as an explicit
    state machine over a plain dict, written from the plain
    English clauses. No shared code with the demo: states are
    dict entries, transitions are a table keyed by
    (state, event), and the snapshot is assembled from the
    dict rather than read off object fields."""

    def __init__(self, threshold, cooldown, trial_limit):
        self.threshold = threshold
        self.cooldown = cooldown
        self.trial_limit = trial_limit
        self.s = {
            "state": CLOSED,
            "failures": 0,
            "trials": 0,
            "regular_out": 0,
            "trial_out": 0,
            "opened_at": None,
            "now": 0,
        }

    def snapshot(self):
        s = self.s
        return (
            s["state"],
            s["failures"],
            s["trials"],
            s["regular_out"],
            s["trial_out"],
            s["opened_at"],
            s["now"],
        )

    def acquire(self):
        s = self.s
        if s["state"] == CLOSED:
            s["regular_out"] += 1
            return REGULAR
        if s["state"] == OPEN:
            cooldown_over = s["now"] >= s["opened_at"] + self.cooldown
            if cooldown_over and s["trial_out"] == 0:
                s["state"] = HALF_OPEN
                s["trials"] = 1
                s["trial_out"] += 1
                return TRIAL
            return None
        # half-open
        if s["trials"] < self.trial_limit:
            s["trials"] += 1
            s["trial_out"] += 1
            return TRIAL
        return None

    def record(self, kind, succeeded):
        s = self.s
        s["regular_out" if kind == REGULAR else "trial_out"] -= 1
        transition = (s["state"], kind, succeeded)
        if transition == (HALF_OPEN, TRIAL, True):
            s.update(state=CLOSED, failures=0, trials=0, opened_at=None)
        elif transition == (HALF_OPEN, TRIAL, False):
            s.update(state=OPEN, trials=0, opened_at=s["now"])
        elif transition == (CLOSED, REGULAR, True):
            s["failures"] = 0
        elif transition == (CLOSED, REGULAR, False):
            s["failures"] += 1
            if s["failures"] == self.threshold:
                s.update(state=OPEN, opened_at=s["now"])
        # All other (state, kind, outcome) triples are
        # stragglers: the count above is the only change.
        return s["state"]

    def advance(self, delta):
        self.s["now"] += delta
        return self.s["now"]


# The only state changes the contract allows, plus staying put.
ALLOWED_TRANSITIONS = {
    (CLOSED, CLOSED),
    (CLOSED, OPEN),
    (OPEN, OPEN),
    (OPEN, HALF_OPEN),
    (HALF_OPEN, HALF_OPEN),
    (HALF_OPEN, CLOSED),
    (HALF_OPEN, OPEN),
}


def test_property_random_sequences_match_reference_model():
    rng = random.Random(20261224)
    sequences = 0
    events = 0
    transitions = {}
    rejections = 0
    for _sequence in range(10_000):
        threshold = rng.choice([1, 2, 2, 3])
        cooldown = rng.choice([1, 2, 3, 5])
        trial_limit = rng.choice([1, 2, 2, 3])
        breaker = CircuitBreaker(threshold, cooldown, trial_limit)
        oracle = ReferenceBreaker(threshold, cooldown, trial_limit)
        sequences += 1
        for _ in range(rng.randrange(6, 15)):
            events += 1
            before_state = breaker.state()
            roll = rng.random()
            outstanding = []
            if oracle.s["regular_out"]:
                outstanding.append(REGULAR)
            if oracle.s["trial_out"]:
                outstanding.append(TRIAL)
            if roll < 0.38 or not outstanding and roll < 0.85:
                result = breaker.try_acquire()
                assert result == oracle.acquire()
                if result is None:
                    rejections += 1
            elif roll < 0.85:
                # Record an outcome for a call actually
                # outstanding, trials preferred so half-open
                # episodes resolve instead of stalling.
                kind = TRIAL if TRIAL in outstanding else REGULAR
                if rng.random() < 0.25 and len(outstanding) > 1:
                    kind = REGULAR
                succeeded = rng.random() < 0.45
                if succeeded:
                    result = breaker.record_success(kind)
                else:
                    result = breaker.record_failure(kind)
                assert result == oracle.record(kind, succeeded)
            else:
                delta = rng.choice([0, 1, 1, 2, 3, 6])
                assert breaker.advance(delta) == oracle.advance(delta)
            snapshot = breaker.snapshot()
            assert snapshot == oracle.snapshot()
            (
                state,
                failures,
                trials_used,
                regular_out,
                trial_out,
                opened_at,
                now,
            ) = snapshot
            # Counts never negative, never above their bounds.
            assert 0 <= failures <= threshold
            assert 0 <= trials_used <= trial_limit
            assert regular_out >= 0 and trial_out >= 0
            assert (before_state, state) in ALLOWED_TRANSITIONS
            key = (before_state, state)
            transitions[key] = transitions.get(key, 0) + 1
    assert sequences == 10_000
    assert events >= 60_000
    # The random walk really exercised every interesting
    # transition and the reject-fast path, not just closed.
    assert transitions[(CLOSED, OPEN)] > 500
    assert transitions[(OPEN, HALF_OPEN)] > 500
    assert transitions[(HALF_OPEN, CLOSED)] > 200
    assert transitions[(HALF_OPEN, OPEN)] > 200
    assert rejections > 1_000


class UnlimitedTrialsBreaker(CircuitBreaker):
    """A deliberately broken breaker: half-open admits trials
    without limit, so a struggling dependency gets the full
    traffic the breaker exists to hold back. Everything else,
    including the cooldown, is kept correct so the trial-limit
    clause is the one that has to catch it."""

    @ensures(lambda self, result, old: _acquire_ok(self, result, old))
    def try_acquire(self):
        if self._state == HALF_OPEN:
            self._trials_used += 1
            self._trial_in_flight += 1
            return TRIAL
        return super().try_acquire()


def test_unlimited_trials_caught_by_acquire_clause():
    breaker = UnlimitedTrialsBreaker(2, 5, 2)
    breaker.record_failure(breaker.try_acquire())
    breaker.record_failure(breaker.try_acquire())
    breaker.advance(5)
    assert breaker.try_acquire() == TRIAL
    assert breaker.try_acquire() == TRIAL
    # Trial limit is 2; the broken third trial is where the
    # clause requires a rejection that changes nothing.
    with pytest.raises(ContractViolation) as excinfo:
        breaker.try_acquire()
    assert excinfo.value.clause == "ensures"
    assert "try_acquire" in excinfo.value.function


class CooldownIgnoringBreaker(CircuitBreaker):
    """A deliberately broken breaker: an open circuit admits a
    trial immediately, ignoring the cooldown, so the
    dependency gets no quiet period to recover in."""

    @ensures(lambda self, result, old: _acquire_ok(self, result, old))
    def try_acquire(self):
        if self._state == OPEN and self._trial_in_flight == 0:
            self._state = HALF_OPEN
            self._trials_used = 1
            self._trial_in_flight += 1
            return TRIAL
        return super().try_acquire()


def test_ignored_cooldown_caught_by_acquire_clause():
    breaker = CooldownIgnoringBreaker(2, 5, 2)
    breaker.record_failure(breaker.try_acquire())
    breaker.record_failure(breaker.try_acquire())
    # Just opened at tick 0 with a cooldown of 5: the clause
    # requires rejection until tick 5.
    with pytest.raises(ContractViolation) as excinfo:
        breaker.try_acquire()
    assert excinfo.value.clause == "ensures"
    assert "try_acquire" in excinfo.value.function


def test_circuit_breaker_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "circuit_breaker.py")
    assert passed, report
    assert report.count("PASS  example_") == 8
