"""Tests for the hysteresis-switch runtime mirror
(demos/hysteresis_switch.py)."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from hysteresis_switch import HysteresisSwitch, _model, _update_ok


def test_starts_in_defined_initial_state():
    switch = HysteresisSwitch(80, 20)
    assert switch.is_on() is False
    assert switch.counts() == (0, 0)
    assert switch.band_width() == 60
    # An in-band first sample answers with the initial state.
    assert switch.update(50) is False
    started_on = HysteresisSwitch(80, 20, initial=True)
    assert started_on.is_on() is True
    assert started_on.update(50) is True
    assert started_on.counts() == (1, 0)


def test_invalid_thresholds_rejected_not_repaired():
    # Equal thresholds are a flapping single-threshold switch;
    # swapped thresholds invert the band. Both raise.
    for on_threshold, off_threshold in ((50, 50), (20, 80), (0, 0)):
        with pytest.raises(ValueError):
            HysteresisSwitch(on_threshold, off_threshold)
    for on_threshold, off_threshold in (
        (80.0, 20),
        (80, "20"),
        (True, 0),
        (80, None),
    ):
        with pytest.raises(ValueError):
            HysteresisSwitch(on_threshold, off_threshold)
    with pytest.raises(ValueError):
        HysteresisSwitch(80, 20, initial=1)


def test_reaching_on_threshold_turns_on_boundary_inclusive():
    switch = HysteresisSwitch(80, 20)
    assert switch.update(79) is False
    assert switch.update(80) is True
    assert switch.counts() == (2, 1)
    # Already on: higher values change nothing but the sample.
    assert switch.update(10_000) is True
    assert switch.counts() == (3, 1)


def test_falling_to_off_threshold_turns_off_boundary_inclusive():
    switch = HysteresisSwitch(80, 20, initial=True)
    assert switch.update(21) is True
    assert switch.update(20) is False
    assert switch.counts() == (2, 1)
    assert switch.update(-10_000) is False
    assert switch.counts() == (3, 1)


def test_inside_band_keeps_prior_state_from_either_start():
    for initial in (False, True):
        switch = HysteresisSwitch(80, 20, initial=initial)
        for value in (21, 79, 50, 21, 79, 35, 65):
            assert switch.update(value) is initial
        assert switch.counts() == (7, 0)


def test_oscillation_inside_band_zero_transitions_unlike_single_threshold():
    # The failure hysteresis exists to prevent: a signal
    # bouncing across a single 50 threshold flips a naive
    # switch on nearly every sample; inside the 20..80 band
    # this switch never flips.
    values = [35, 65] * 50
    naive_state = False
    naive_transitions = 0
    for value in values:
        decided = value >= 50
        if decided is not naive_state:
            naive_transitions += 1
        naive_state = decided
    assert naive_transitions == 99
    switch = HysteresisSwitch(80, 20)
    assert [switch.update(value) for value in values] == [False] * 100
    assert switch.counts() == (100, 0)


def test_repeated_value_never_retransitions():
    switch = HysteresisSwitch(80, 20)
    outputs = [switch.update(90) for _ in range(5)]
    outputs += [switch.update(50) for _ in range(5)]
    outputs += [switch.update(10) for _ in range(5)]
    outputs += [switch.update(50) for _ in range(5)]
    assert outputs == [True] * 10 + [False] * 10
    assert switch.counts() == (20, 2)


def test_transitions_only_on_crossings_counted_exactly():
    switch = HysteresisSwitch(80, 20)
    values = [50, 80, 79, 21, 20, 79, 80, 20, 80, 20]
    outputs = [switch.update(value) for value in values]
    assert outputs == [
        False,
        True,
        True,
        True,
        False,
        False,
        True,
        False,
        True,
        False,
    ]
    assert switch.counts() == (10, 6)
    assert _model(switch) == (False, 10, 6)


def test_same_in_band_value_answers_from_history_through_state():
    # History matters, but only through the state: the same
    # in-band 50 is off after no crossing and on after an
    # on-crossing, and two switches fed the same sequence
    # agree on every output (clause 5).
    values = [50, 85, 50, 15, 50, 90, 50]
    first = HysteresisSwitch(80, 20)
    second = HysteresisSwitch(80, 20)
    first_outputs = [first.update(value) for value in values]
    second_outputs = [second.update(value) for value in values]
    assert first_outputs == second_outputs
    assert first_outputs == [False, True, True, False, False, True, True]


def test_monotonic_sweeps_cross_once_each_way():
    switch = HysteresisSwitch(80, 20)
    up = [switch.update(value) for value in range(0, 101, 5)]
    assert up == [False] * 16 + [True] * 5
    assert switch.counts() == (21, 1)
    down = [switch.update(value) for value in range(100, -1, -5)]
    assert down == [True] * 16 + [False] * 5
    assert switch.counts() == (42, 2)


def test_monotonic_sequence_from_on_start_at_most_two_transitions():
    # Non-decreasing from an on start: one off-transition at
    # the low end, then at most one on-transition, never an
    # off-transition after it (clause 5).
    switch = HysteresisSwitch(80, 20, initial=True)
    outputs = [switch.update(value) for value in (0, 30, 50, 85, 90)]
    assert outputs == [False, False, False, True, True]
    assert switch.counts() == (5, 2)


def test_classify_regions_and_purity():
    switch = HysteresisSwitch(80, 20)
    switch.update(90)
    before = _model(switch)
    assert switch.classify(80) is True
    assert switch.classify(10_000) is True
    assert switch.classify(20) is False
    assert switch.classify(-10_000) is False
    assert switch.classify(21) is None
    assert switch.classify(79) is None
    # Classifying the off region did not turn the switch off.
    assert _model(switch) == before
    assert switch.is_on() is True


def test_queries_mutate_nothing():
    switch = HysteresisSwitch(80, 20, initial=True)
    switch.update(50)
    before = _model(switch)
    assert switch.is_on() is True
    assert switch.counts() == (1, 0)
    assert switch.band_width() == 60
    assert switch.classify(50) is None
    assert _model(switch) == before


def test_invalid_value_raises_and_changes_nothing():
    switch = HysteresisSwitch(80, 20)
    switch.update(90)
    before = _model(switch)
    for bad in (True, 50.0, "50", None):
        with pytest.raises(ContractViolation) as excinfo:
            switch.update(bad)
        assert excinfo.value.clause == "requires"
    for bad in (True, 50.0, "50", None):
        with pytest.raises(ValueError):
            switch.classify(bad)
    assert _model(switch) == before


def test_reset_restores_initial_and_replays_sequence():
    values = [50, 85, 60, 15, 50, 90, 30, 10]
    for initial in (False, True):
        switch = HysteresisSwitch(80, 20, initial=initial)
        first = [switch.update(value) for value in values]
        switch.reset()
        assert switch.is_on() is initial
        assert switch.counts() == (0, 0)
        assert switch.band_width() == 60
        second = [switch.update(value) for value in values]
        assert first == second


def test_negative_thresholds_and_minimal_band():
    # A below-zero alert: on at -10, off at -50.
    switch = HysteresisSwitch(-10, -50)
    assert switch.band_width() == 40
    assert switch.update(-30) is False
    assert switch.update(-10) is True
    assert switch.update(-49) is True
    assert switch.update(-50) is False
    # Width 1: no integer lies strictly inside, so every
    # sample is an outer crossing and classify is never None.
    narrow = HysteresisSwitch(21, 20)
    assert narrow.band_width() == 1
    assert narrow.classify(20) is False
    assert narrow.classify(21) is True
    assert narrow.update(21) is True
    assert narrow.update(20) is False
    assert narrow.counts() == (2, 2)


def test_huge_thresholds_and_values():
    switch = HysteresisSwitch(2**63, -(2**63))
    assert switch.band_width() == 2**64
    assert switch.update(2**63 - 1) is False
    assert switch.update(2**63) is True
    assert switch.update(-(2**63) + 1) is True
    assert switch.update(-(2**63)) is False
    assert switch.counts() == (4, 2)


class ReferenceHysteresisSwitch:
    """Independent oracle: the contract as the three region
    rules over a plain dict, written from the plain-English
    clauses. No shared code with the demo."""

    def __init__(self, on_threshold, off_threshold, initial):
        self.on_threshold = on_threshold
        self.off_threshold = off_threshold
        self.s = {"on": initial, "samples": 0, "transitions": 0}

    def update(self, value):
        if value >= self.on_threshold:
            decided = True
        elif value <= self.off_threshold:
            decided = False
        else:
            decided = self.s["on"]
        if decided is not self.s["on"]:
            self.s["transitions"] += 1
        self.s["on"] = decided
        self.s["samples"] += 1
        return decided


def test_property_random_sequences_match_oracle():
    # Seeded random input sequences against the independent
    # oracle, output and model checked after every sample;
    # the contractcheck ensures clause also runs on every
    # update. Configurations vary per sequence -- off
    # threshold, band width (1 included, so the no-interior
    # edge occurs), initial state -- and values are drawn
    # from inside the band, at and beyond each outer
    # threshold, and uniformly across the whole range, so
    # in-band holds and both crossings are common.
    rng = random.Random(20261230)
    sequences = 0
    total_samples = 0
    transitions = on_transitions = off_transitions = 0
    in_band_samples = outer_samples = 0
    sequences_with_transition = sequences_ending_on = 0
    for _sequence in range(12_500):
        sequences += 1
        off_threshold = rng.randrange(-50, 51)
        on_threshold = off_threshold + rng.randrange(1, 61)
        initial = rng.random() < 0.5
        switch = HysteresisSwitch(
            on_threshold, off_threshold, initial=initial
        )
        oracle = ReferenceHysteresisSwitch(
            on_threshold, off_threshold, initial
        )
        sequence_transitions = 0
        for _ in range(rng.randrange(6, 15)):
            roll = rng.random()
            if roll < 0.35:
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
            was_on = oracle.s["on"]
            expected = oracle.update(value)
            result = switch.update(value)
            assert result is expected
            total_samples += 1
            if off_threshold < value < on_threshold:
                in_band_samples += 1
                # No flapping: an in-band sample never moves
                # the state, whatever came before (clause 3).
                assert result is was_on
            else:
                outer_samples += 1
            if expected is not was_on:
                transitions += 1
                sequence_transitions += 1
                if expected:
                    on_transitions += 1
                else:
                    off_transitions += 1
            assert _model(switch) == (
                oracle.s["on"],
                oracle.s["samples"],
                oracle.s["transitions"],
            )
        if sequence_transitions:
            sequences_with_transition += 1
        if oracle.s["on"]:
            sequences_ending_on += 1
    assert sequences == 12_500
    # Every path really occurred; the oracle agreement is not
    # a trivial-path artifact.
    assert total_samples > 100_000
    assert in_band_samples > 20_000
    assert outer_samples > 50_000
    assert on_transitions > 5_000
    assert off_transitions > 5_000
    assert sequences_with_transition > 10_000
    assert 0 < sequences_ending_on < sequences


class SingleThresholdSwitch(HysteresisSwitch):
    """A deliberately broken switch: one threshold at the
    band's midpoint decides every sample, so a signal
    oscillating inside the band flaps the output on every
    crossing of the midpoint -- the alert storm hysteresis
    exists to prevent."""

    @ensures(
        lambda self, value, result, old: _update_ok(
            self, value, result, old
        )
    )
    def update(self, value):
        midpoint = (self._on_threshold + self._off_threshold) // 2
        # The bug: the prior state is ignored; 40 is inside
        # the 20..80 band and must hold the state, but the
        # midpoint rule turns the switch off (clause 3).
        decided = value >= midpoint
        if decided is not self._on:
            self._transitions += 1
        self._on = decided
        self._samples += 1
        return self._on


def test_single_threshold_flapping_caught_by_update_clause():
    switch = SingleThresholdSwitch(80, 20)
    assert switch.update(90) is True
    with pytest.raises(ContractViolation) as excinfo:
        switch.update(40)
    assert excinfo.value.clause == "ensures"
    assert "update" in excinfo.value.function


class SwappedThresholdSwitch(HysteresisSwitch):
    """A deliberately broken switch: the thresholds are
    consulted swapped -- reaching the off threshold turns it
    on -- so an in-band value switches it on and the band
    protects nothing."""

    @ensures(
        lambda self, value, result, old: _update_ok(
            self, value, result, old
        )
    )
    def update(self, value):
        # The bug: on/off thresholds swapped in the decision.
        # 50 is inside the 20..80 band and must hold the off
        # state, but value >= off_threshold turns it on
        # (clauses 1-3).
        if value >= self._off_threshold:
            decided = True
        elif value <= self._on_threshold:
            decided = False
        else:
            decided = self._on
        if decided is not self._on:
            self._transitions += 1
        self._on = decided
        self._samples += 1
        return self._on


def test_swapped_thresholds_caught_by_update_clause():
    switch = SwappedThresholdSwitch(80, 20)
    with pytest.raises(ContractViolation) as excinfo:
        switch.update(50)
    assert excinfo.value.clause == "ensures"
    assert "update" in excinfo.value.function


def test_hysteresis_switch_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "hysteresis_switch.py")
    assert passed, report
    assert "Contracts registered (7)" in report
    assert report.count("PASS  example_") == 8
