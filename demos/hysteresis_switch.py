"""Runtime mirror of projects/hysteresis-switch.

The Rattle project's contract: a threshold switch with
separate on and off thresholds (a Schmitt trigger) for
alerting and control, where an alert that flaps on every
sample near one threshold is a contract violation, not
noise to filter downstream. Values and thresholds are
integers in the caller's units (scale a float sensor before
calling; rounding at a boundary is the caller's decision,
stated in the README's failure modes). A switch is
configured with an on threshold strictly above its off
threshold and a defined initial state (off unless the caller
says on). ``update(value)`` turns the switch on when the
value reaches the on threshold, off when it falls to the
off threshold, and leaves the state untouched for every
value strictly between them -- the band. Seven clauses
state the contract:

1. Valid band: construction requires integer thresholds
   with on_threshold > off_threshold and a boolean initial
   state; equal or swapped thresholds (on <= off) are
   rejected at construction, never silently repaired.
   band_width() is on_threshold - off_threshold, at least
   1, and the thresholds never change after construction.
2. Outer crossings decide: update(value) with
   value >= on_threshold returns True, and with
   value <= off_threshold returns False, whatever the prior
   state was. The boundary values themselves cross:
   reaching the on threshold turns on, falling to the off
   threshold turns off.
3. No flapping inside the band: update(value) with
   off_threshold < value < on_threshold returns the prior
   state unchanged. A signal oscillating anywhere inside
   the band -- the case that makes a single-threshold alert
   flap on every sample -- causes zero transitions, from
   either starting state, for as long as it stays inside.
4. Transitions only on crossings, counted exactly: the
   state changes if and only if the switch was off and the
   value reached the on threshold, or was on and the value
   fell to the off threshold. Each update counts exactly
   one sample; the transition count rises by exactly one
   on a change and not at all otherwise, so transitions
   never exceed samples, transitions alternate direction,
   and repeating the same value never re-transitions.
5. History only through state, and monotonic crossings:
   the output of update is a function of the prior state,
   the value, and the fixed thresholds alone -- no clock,
   no randomness, no memory of earlier values beyond the
   state they left. The same configuration, initial state,
   and input sequence give the same output sequence. A
   non-decreasing input sequence makes at most one
   on-transition and no off-transition after it (at most
   one transition in all from an off start), so a monotone
   sweep from at or below the off threshold to at or above
   the on threshold ends on with exactly one on-transition;
   non-increasing sequences are symmetric.
6. Initial state and reset: a new switch is in its initial
   state with zero samples and zero transitions, before
   any value is seen -- the in-band answer at startup is
   the initial state, defined, not a guess. reset()
   restores the initial state and zeroes both counters,
   thresholds untouched, so replaying the same input
   sequence after a reset repeats the same outputs.
7. Queries and classification: is_on() is the current
   state, counts() is (samples, transitions), and
   classify(value) is True at or above the on threshold,
   False at or below the off threshold, and None strictly
   inside the band -- what an outer crossing would decide,
   without deciding it. Queries mutate nothing. A
   non-integer value to update is a contract violation and
   changes nothing; to classify it raises ValueError and
   changes nothing.

This module states the same contract with contractcheck
decorators, in terms of the switch's model -- (on, samples,
transitions) -- and checks it at run time. One honest
difference: Python integers are unbounded, so thresholds
and values of any magnitude work here, while the Rattle
program carries i64 thresholds and values and requires
them bounded so the band width fits an i64; the contract
shape is the same in both. Runtime checking covers the
executions tried; the Rattle proof would cover all inputs.

Run the checker:  python -m contractcheck check demos/hysteresis_switch.py
"""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ContractViolation, ensures, requires


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _model(switch):
    """The switch's model -- the contract's vocabulary:
    (on, samples, transitions). The thresholds and the
    initial state are fixed at construction and are checked
    alongside the model in the clauses, since "the
    thresholds never change" and "reset restores the
    initial state" are statements about them."""
    return (switch._on, switch._samples, switch._transitions)


def _expected_next(switch, was_on, value):
    """The state after one update, from the plain-English
    clauses: at or above the on threshold decides on, at or
    below the off threshold decides off, strictly inside
    the band keeps the prior state (clauses 2 and 3)."""
    if value >= switch._on_threshold:
        return True
    if value <= switch._off_threshold:
        return False
    return was_on


def _well_formed(switch):
    """The invariant every state must satisfy: a valid band
    (on strictly above off, clause 1), a boolean state and
    initial state, and counters that cannot have counted a
    transition without a sample (clause 4)."""
    return (
        _is_int(switch._on_threshold)
        and _is_int(switch._off_threshold)
        and switch._off_threshold < switch._on_threshold
        and type(switch._on) is bool
        and type(switch._initial) is bool
        and 0 <= switch._transitions <= switch._samples
    )


def _thresholds_unchanged(switch, old):
    return (
        switch._on_threshold == old.self._on_threshold
        and switch._off_threshold == old.self._off_threshold
        and switch._initial is old.self._initial
    )


def _update_ok(switch, value, result, old):
    was_on, old_samples, old_transitions = _model(old.self)
    expected = _expected_next(switch, was_on, value)
    # The result is the decided state, exactly one sample is
    # counted, and the transition counter moves exactly when
    # the state changed -- a switch that flaps inside the
    # band, decides by a single threshold, or swaps the
    # thresholds fails the expected-state equation even when
    # its counters are honest (clauses 2-5).
    return (
        result is expected
        and _model(switch)
        == (
            expected,
            old_samples + 1,
            old_transitions + (1 if expected is not was_on else 0),
        )
        and _thresholds_unchanged(switch, old)
        and _well_formed(switch)
    )


def _classify_ok(switch, value, result, old):
    if value >= switch._on_threshold:
        expected = True
    elif value <= switch._off_threshold:
        expected = False
    else:
        expected = None
    # Classification reports the region and decides nothing:
    # model and thresholds are the old ones (clause 7).
    return (
        result is expected
        and _model(switch) == _model(old.self)
        and _thresholds_unchanged(switch, old)
    )


def _reset_ok(switch, result, old):
    # Back to the defined initial state with both counters
    # zeroed, so the same input sequence replays the same
    # outputs (clause 6).
    return (
        result is None
        and _model(switch) == (switch._initial, 0, 0)
        and _thresholds_unchanged(switch, old)
        and _well_formed(switch)
    )


def _is_on_ok(switch, result, old):
    return (
        result is _model(old.self)[0]
        and _model(switch) == _model(old.self)
        and _thresholds_unchanged(switch, old)
    )


def _counts_ok(switch, result, old):
    _on, samples, transitions = _model(old.self)
    return (
        result == (samples, transitions)
        and _model(switch) == _model(old.self)
        and _thresholds_unchanged(switch, old)
    )


def _band_width_ok(switch, result, old):
    return (
        result == switch._on_threshold - switch._off_threshold
        and result >= 1
        and _model(switch) == _model(old.self)
        and _thresholds_unchanged(switch, old)
    )


class HysteresisSwitch:
    """A threshold switch with separate on/off thresholds.

    update(value) returns the state after the sample: True
    when value reaches on_threshold, False when it falls to
    off_threshold, and the unchanged prior state for every
    value strictly between them. The switch starts in
    ``initial`` (off by default) before any sample, so an
    in-band first sample answers with the initial state.
    reset() restores that initial state and zeroes the
    sample and transition counters. Values and thresholds
    are integers in the caller's units.
    """

    def __init__(self, on_threshold, off_threshold, initial=False):
        for name, threshold in (
            ("on_threshold", on_threshold),
            ("off_threshold", off_threshold),
        ):
            if not _is_int(threshold):
                raise ValueError(
                    f"{name} must be an integer, got {threshold!r}"
                )
        if on_threshold <= off_threshold:
            raise ValueError(
                "on_threshold must be strictly above "
                f"off_threshold, got on={on_threshold!r} "
                f"off={off_threshold!r}: equal thresholds are a "
                "single-threshold switch that flaps, and swapped "
                "thresholds invert the band; neither is repaired "
                "silently"
            )
        if type(initial) is not bool:
            raise ValueError(
                f"initial must be a boolean, got {initial!r}"
            )
        self._on_threshold = on_threshold
        self._off_threshold = off_threshold
        self._initial = initial
        self._on = initial
        self._samples = 0
        self._transitions = 0

    @requires(lambda self, value: _is_int(value))
    @ensures(
        lambda self, value, result, old: _update_ok(
            self, value, result, old
        )
    )
    def update(self, value):
        """Feed one sample; return the state after it. At or
        above the on threshold the switch is on, at or below
        the off threshold it is off, and strictly inside the
        band the prior state stands -- that standing is the
        hysteresis."""
        if value >= self._on_threshold:
            decided = True
        elif value <= self._off_threshold:
            decided = False
        else:
            decided = self._on
        if decided is not self._on:
            self._transitions += 1
        self._on = decided
        self._samples += 1
        return self._on

    @ensures(
        lambda self, value, result, old: _classify_ok(
            self, value, result, old
        )
    )
    def classify(self, value):
        """The region a value falls in, without feeding it:
        True at or above the on threshold, False at or below
        the off threshold, None strictly inside the band.
        Pure."""
        if not _is_int(value):
            raise ValueError(
                f"value must be an integer, got {value!r}"
            )
        if value >= self._on_threshold:
            return True
        if value <= self._off_threshold:
            return False
        return None

    @ensures(lambda self, result, old: _reset_ok(self, result, old))
    def reset(self):
        """Back to the defined initial state, counters
        zeroed, thresholds untouched: replaying the same
        input sequence repeats the same outputs."""
        self._on = self._initial
        self._samples = 0
        self._transitions = 0
        return None

    @ensures(lambda self, result, old: _is_on_ok(self, result, old))
    def is_on(self):
        """The current state. Pure."""
        return self._on

    @ensures(lambda self, result, old: _counts_ok(self, result, old))
    def counts(self):
        """(samples, transitions) since construction or the
        last reset. Pure."""
        return (self._samples, self._transitions)

    @ensures(
        lambda self, result, old: _band_width_ok(self, result, old)
    )
    def band_width(self):
        """on_threshold - off_threshold, at least 1: the
        width of the no-flap band. Pure."""
        return self._on_threshold - self._off_threshold


def example_initial_state_defined_and_invalid_thresholds_rejected():
    # Before any sample the state is the initial state, so
    # an in-band first sample has a defined answer.
    switch = HysteresisSwitch(80, 20)
    if switch.is_on() is not False or switch.counts() != (0, 0):
        return False
    if switch.update(50) is not False:
        return False
    started_on = HysteresisSwitch(80, 20, initial=True)
    if started_on.update(50) is not True:
        return False
    # Equal and swapped thresholds are rejected, not repaired.
    for on_threshold, off_threshold in ((50, 50), (20, 80)):
        try:
            HysteresisSwitch(on_threshold, off_threshold)
        except ValueError:
            continue
        return False
    return switch.band_width() == 60


def example_reaching_on_threshold_turns_on():
    switch = HysteresisSwitch(80, 20)
    # Inside the band, even one below the threshold: still off.
    if switch.update(79) is not False:
        return False
    # Reaching the threshold itself crosses.
    if switch.update(80) is not True:
        return False
    return switch.counts() == (2, 1)


def example_falling_to_off_threshold_turns_off():
    switch = HysteresisSwitch(80, 20, initial=True)
    # Inside the band, even one above the threshold: still on.
    if switch.update(21) is not True:
        return False
    # Falling to the threshold itself crosses.
    if switch.update(20) is not False:
        return False
    return switch.counts() == (2, 1)


def example_oscillation_inside_band_never_flaps():
    # A signal bouncing between 35 and 65 forever: a single
    # threshold at 50 flips on every sample, this switch --
    # band 20..80 -- never flips, from either start.
    values = [35, 65] * 50
    naive_state = False
    naive_transitions = 0
    for value in values:
        decided = value >= 50
        if decided is not naive_state:
            naive_transitions += 1
        naive_state = decided
    if naive_transitions != 99:
        return False
    for initial in (False, True):
        switch = HysteresisSwitch(80, 20, initial=initial)
        outputs = [switch.update(value) for value in values]
        if outputs != [initial] * len(values):
            return False
        if switch.counts() != (100, 0):
            return False
    return True


def example_repeated_value_never_retransitions():
    switch = HysteresisSwitch(80, 20)
    outputs = [switch.update(90) for _ in range(5)]
    outputs += [switch.update(50) for _ in range(5)]
    outputs += [switch.update(10) for _ in range(5)]
    if outputs != [True] * 10 + [False] * 5:
        return False
    # Fifteen samples, exactly the two real crossings counted.
    return switch.counts() == (15, 2)


def example_monotonic_sweeps_cross_once_each_way():
    switch = HysteresisSwitch(80, 20)
    up = [switch.update(value) for value in range(0, 101, 5)]
    # One on-transition on the way up, at the 80 sample, and
    # no off-transition after it (clause 5).
    if up.count(True) != 5 or switch.counts() != (21, 1):
        return False
    down = [switch.update(value) for value in range(100, -1, -5)]
    if down.count(False) != 5:
        return False
    return switch.counts() == (42, 2) and switch.is_on() is False


def example_reset_restores_initial_and_replays():
    values = [50, 85, 60, 15, 50, 90, 30]
    switch = HysteresisSwitch(80, 20, initial=True)
    first = [switch.update(value) for value in values]
    switch.reset()
    if switch.is_on() is not True or switch.counts() != (0, 0):
        return False
    second = [switch.update(value) for value in values]
    return first == second


def example_random_sequences_match_oracle():
    # Independent oracle: the contract as a plain dict and
    # the three region rules, written from the plain-English
    # clauses. No shared code with the implementation.
    rng = random.Random(20261230)
    for _sequence in range(100):
        off_threshold = rng.randrange(-50, 51)
        on_threshold = off_threshold + rng.randrange(1, 61)
        initial = rng.random() < 0.5
        switch = HysteresisSwitch(
            on_threshold, off_threshold, initial=initial
        )
        oracle = {"on": initial, "samples": 0, "transitions": 0}
        for _ in range(50):
            roll = rng.random()
            if roll < 0.35:
                # Inside the band when it has an interior.
                if on_threshold - off_threshold > 1:
                    value = rng.randrange(
                        off_threshold + 1, on_threshold
                    )
                else:
                    value = rng.choice((off_threshold, on_threshold))
            elif roll < 0.6:
                value = on_threshold + rng.randrange(0, 21)
            elif roll < 0.85:
                value = off_threshold - rng.randrange(0, 21)
            else:
                value = rng.randrange(
                    off_threshold - 20, on_threshold + 21
                )
            if value >= on_threshold:
                decided = True
            elif value <= off_threshold:
                decided = False
            else:
                decided = oracle["on"]
            if decided is not oracle["on"]:
                oracle["transitions"] += 1
            oracle["on"] = decided
            oracle["samples"] += 1
            if switch.update(value) is not decided:
                return False
            if _model(switch) != (
                oracle["on"],
                oracle["samples"],
                oracle["transitions"],
            ):
                return False
    return True
