"""Tests for the backoff-scheduler runtime mirror
(demos/backoff_scheduler.py)."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from backoff_scheduler import (
    JITTER_MODES,
    BackoffScheduler,
    _model,
    _reset_ok,
    _schedule_ok,
)


def test_starts_at_attempt_zero_with_no_draws():
    scheduler = BackoffScheduler(100, 2, 1000, 8, jitter="full", seed=1)
    assert scheduler.next_attempt() == 0
    assert scheduler.remaining() == 8
    assert scheduler.exhausted() is False
    assert _model(scheduler) == (0, 0)


def test_no_jitter_exact_sequence_then_cap():
    scheduler = BackoffScheduler(100, 2, 1000, 8)
    delays = [scheduler.schedule(attempt) for attempt in range(8)]
    assert delays == [100, 200, 400, 800, 1000, 1000, 1000, 1000]
    # No jitter means no draws, ever.
    assert _model(scheduler) == (8, 0)
    assert scheduler.remaining() == 0
    assert scheduler.exhausted() is True


def test_nominal_non_decreasing_and_never_above_cap():
    for base, multiplier, cap in (
        (1, 1, 1),
        (100, 1, 1000),
        (100, 2, 1000),
        (3, 3, 10_000),
        (999, 10, 1000),
        (1000, 2, 1000),
    ):
        scheduler = BackoffScheduler(base, multiplier, cap, 40)
        nominals = [scheduler.nominal_delay(a) for a in range(40)]
        assert nominals == sorted(nominals)
        assert all(0 <= nominal <= cap for nominal in nominals)
        assert nominals[0] == min(base, cap)


def test_multiplier_one_is_constant():
    scheduler = BackoffScheduler(100, 1, 1000, 5)
    assert [scheduler.schedule(a) for a in range(5)] == [100] * 5
    assert scheduler.nominal_delay(10_000) == 100


def test_cap_below_base_caps_from_the_first_attempt():
    scheduler = BackoffScheduler(5000, 2, 1000, 4)
    assert [scheduler.schedule(a) for a in range(4)] == [1000] * 4


def test_full_jitter_within_zero_and_nominal():
    scheduler = BackoffScheduler(
        1000, 1, 1000, 50, jitter="full", seed=3
    )
    delays = [scheduler.schedule(0) for _ in range(50)]
    assert all(0 <= delay <= 1000 for delay in delays)
    # The jitter really spreads: not every draw is the nominal.
    assert min(delays) < 500
    assert _model(scheduler) == (1, 50)


def test_equal_jitter_at_least_half_nominal():
    scheduler = BackoffScheduler(
        1000, 1, 1000, 50, jitter="equal", seed=3
    )
    delays = [scheduler.schedule(0) for _ in range(50)]
    assert all(500 <= delay <= 1000 for delay in delays)
    assert min(delays) < 1000
    assert _model(scheduler) == (1, 50)


def test_jitter_never_exceeds_cap_at_capped_attempts():
    for jitter in ("full", "equal"):
        scheduler = BackoffScheduler(
            100, 2, 1000, 30, jitter=jitter, seed=99
        )
        for attempt in range(30):
            delay = scheduler.schedule(attempt)
            assert delay is not None
            assert 0 <= delay <= 1000
            if jitter == "equal":
                assert delay >= scheduler.nominal_delay(attempt) // 2


def test_exhausted_returns_none_and_changes_nothing():
    scheduler = BackoffScheduler(100, 2, 1000, 3, jitter="full", seed=7)
    for attempt in range(3):
        assert scheduler.schedule(attempt) is not None
    before = (_model(scheduler), scheduler._rng.getstate())
    assert scheduler.schedule(3) is None
    assert scheduler.schedule(4) is None
    assert scheduler.schedule(10_000) is None
    assert (_model(scheduler), scheduler._rng.getstate()) == before


def test_same_seed_same_sequence_different_seed_differs():
    def run(seed):
        scheduler = BackoffScheduler(
            100, 2, 10_000, 10, jitter="full", seed=seed
        )
        return [scheduler.schedule(a) for a in range(10)]

    assert run(1) == run(1)
    assert run(1) != run(2)


def test_injected_rng_is_the_generator_used():
    # An injected Random with a known seed gives the same
    # sequence as the seed route, and the caller's object is
    # the one advanced.
    injected = random.Random(42)
    scheduler = BackoffScheduler(
        100, 2, 10_000, 5, jitter="full", rng=injected
    )
    delays = [scheduler.schedule(a) for a in range(5)]
    seeded = BackoffScheduler(100, 2, 10_000, 5, jitter="full", seed=42)
    assert delays == [seeded.schedule(a) for a in range(5)]
    assert injected.getstate() == seeded._rng.getstate()


def test_reset_repeats_sequence_and_zeroes_counters():
    scheduler = BackoffScheduler(50, 3, 5000, 10, jitter="equal", seed=42)
    first = [scheduler.schedule(a) for a in range(10)]
    assert scheduler.exhausted() is True
    scheduler.reset()
    assert _model(scheduler) == (0, 0)
    assert scheduler.next_attempt() == 0
    assert scheduler.remaining() == 10
    assert scheduler.exhausted() is False
    second = [scheduler.schedule(a) for a in range(10)]
    assert first == second


def test_reset_mid_sequence_restores_initial_state():
    scheduler = BackoffScheduler(50, 3, 5000, 10, jitter="full", seed=9)
    first_three = [scheduler.schedule(a) for a in range(3)]
    scheduler.reset()
    assert [scheduler.schedule(a) for a in range(3)] == first_three


def test_huge_attempt_is_overflow_safe():
    scheduler = BackoffScheduler(
        100, 2, 1000, 20_000, jitter="full", seed=1
    )
    # Attempt 10,000: nominal is the cap, reached by stopping
    # at the cap -- 2**10000 is never formed, and the loop
    # stops after at most 64 multiplications.
    assert scheduler.nominal_delay(10_000) == 1000
    delay = scheduler.schedule(10_000)
    assert delay is not None and 0 <= delay <= 1000
    assert scheduler.next_attempt() == 10_001
    # Even an attempt beyond any u64 counter of retries is a
    # nominal query, not a hang.
    assert scheduler.nominal_delay(10**9) == 1000


def test_queries_mutate_nothing_and_draw_nothing():
    scheduler = BackoffScheduler(100, 2, 1000, 8, jitter="full", seed=5)
    before = (_model(scheduler), scheduler._rng.getstate())
    assert scheduler.nominal_delay(3) == 800
    assert scheduler.next_attempt() == 0
    assert scheduler.remaining() == 8
    assert scheduler.exhausted() is False
    assert (_model(scheduler), scheduler._rng.getstate()) == before
    # The first scheduled delay is the fresh scheduler's first:
    # the queries consumed no draw.
    fresh = BackoffScheduler(100, 2, 1000, 8, jitter="full", seed=5)
    assert scheduler.schedule(0) == fresh.schedule(0)


def test_remaining_and_exhausted_track_sequential_use():
    scheduler = BackoffScheduler(100, 2, 1000, 3)
    assert (scheduler.remaining(), scheduler.exhausted()) == (3, False)
    scheduler.schedule(0)
    assert (scheduler.remaining(), scheduler.exhausted()) == (2, False)
    scheduler.schedule(1)
    scheduler.schedule(2)
    assert (scheduler.remaining(), scheduler.exhausted()) == (0, True)
    assert scheduler.schedule(3) is None


def test_out_of_order_attempts_draw_in_call_order():
    # schedule() refuses only attempts at or beyond the max;
    # jitter draws happen in call order, so presenting attempt
    # 2 before attempt 0 draws for attempt 2 first. The
    # sequence is deterministic from the seed and the calls.
    scheduler = BackoffScheduler(100, 2, 10_000, 10, jitter="full", seed=42)
    oracle_rng = random.Random(42)
    assert scheduler.schedule(2) == oracle_rng.randrange(401)
    assert scheduler.schedule(0) == oracle_rng.randrange(101)
    assert scheduler.next_attempt() == 1


def test_invalid_configuration_raises():
    for kwargs in (
        dict(base_delay=0, multiplier=2, max_delay=1000, max_attempts=3),
        dict(base_delay=100, multiplier=0, max_delay=1000, max_attempts=3),
        dict(base_delay=100, multiplier=2, max_delay=0, max_attempts=3),
        dict(base_delay=100, multiplier=2, max_delay=1000, max_attempts=0),
        dict(base_delay=True, multiplier=2, max_delay=1000, max_attempts=3),
        dict(base_delay=100, multiplier=2, max_delay=1000, max_attempts=-1),
        dict(
            base_delay=100,
            multiplier=2,
            max_delay=1000,
            max_attempts=3,
            jitter="some",
        ),
        dict(
            base_delay=100,
            multiplier=2,
            max_delay=1000,
            max_attempts=3,
            seed=1,
            rng=random.Random(1),
        ),
        dict(
            base_delay=100,
            multiplier=2,
            max_delay=1000,
            max_attempts=3,
            rng=object(),
        ),
    ):
        with pytest.raises(ValueError):
            BackoffScheduler(**kwargs)


def test_invalid_attempt_raises_and_changes_nothing():
    scheduler = BackoffScheduler(100, 2, 1000, 8, jitter="full", seed=1)
    before = (_model(scheduler), scheduler._rng.getstate())
    for bad in (-1, True, 1.5, "0", None):
        with pytest.raises(ContractViolation) as excinfo:
            scheduler.schedule(bad)
        assert excinfo.value.clause == "requires"
    for bad in (-1, True, 1.5, "0", None):
        with pytest.raises(ValueError):
            scheduler.nominal_delay(bad)
    assert (_model(scheduler), scheduler._rng.getstate()) == before


class ReferenceBackoffScheduler:
    """Independent oracle: the contract as plain arithmetic
    plus its own random.Random, written from the plain-English
    clauses. No shared code with the demo: the nominal is the
    closed form min(cap, base * multiplier**attempt) -- attempts
    in this test stay small, so the power is safe to form --
    and the state is a plain dict."""

    def __init__(self, base, multiplier, cap, max_attempts, jitter, seed):
        self.base = base
        self.multiplier = multiplier
        self.cap = cap
        self.max_attempts = max_attempts
        self.jitter = jitter
        self.seed = seed
        self.rng = random.Random(seed)
        self.s = {"next_attempt": 0, "draws": 0}

    def nominal(self, attempt):
        return min(self.cap, self.base * self.multiplier**attempt)

    def schedule(self, attempt):
        if attempt >= self.max_attempts:
            return None
        nominal = self.nominal(attempt)
        if self.jitter == "none":
            delay = nominal
        elif self.jitter == "full":
            delay = self.rng.randrange(nominal + 1)
            self.s["draws"] += 1
        else:
            half = nominal // 2
            delay = half + self.rng.randrange(nominal - half + 1)
            self.s["draws"] += 1
        self.s["next_attempt"] = attempt + 1
        return delay

    def reset(self):
        self.rng = random.Random(self.seed)
        self.s = {"next_attempt": 0, "draws": 0}


def test_property_random_operations_match_oracle():
    # Seeded random operations against the independent oracle,
    # result and model checked after every operation; the
    # contractcheck ensures clauses also run on every call.
    # Configurations vary per trial -- base, multiplier, cap,
    # max attempts, jitter mode, seed -- and presented attempts
    # run past the max so exhaustion refusals are common.
    rng = random.Random(20261229)
    total_operations = 0
    scheduled = refused = 0
    capped = jittered = 0
    resets = nominal_queries = state_queries = 0
    for _trial in range(50):
        base = rng.randrange(1, 21)
        multiplier = rng.randrange(1, 4)
        cap = rng.randrange(5, 201)
        max_attempts = rng.randrange(1, 13)
        jitter = rng.choice(JITTER_MODES)
        seed = rng.randrange(0, 1_000_000)
        scheduler = BackoffScheduler(
            base, multiplier, cap, max_attempts, jitter=jitter, seed=seed
        )
        oracle = ReferenceBackoffScheduler(
            base, multiplier, cap, max_attempts, jitter, seed
        )
        for _ in range(250):
            total_operations += 1
            attempt = rng.randrange(0, max_attempts + 3)
            roll = rng.random()
            if roll < 0.55:
                expected = oracle.schedule(attempt)
                result = scheduler.schedule(attempt)
                assert result == expected
                if expected is None:
                    refused += 1
                else:
                    scheduled += 1
                    assert 0 <= result <= cap
                    if oracle.nominal(attempt) == cap:
                        capped += 1
                    if jitter != "none":
                        jittered += 1
                        if jitter == "full":
                            assert result <= oracle.nominal(attempt)
                        else:
                            assert (
                                oracle.nominal(attempt) // 2
                                <= result
                                <= oracle.nominal(attempt)
                            )
            elif roll < 0.70:
                assert scheduler.nominal_delay(attempt) == oracle.nominal(
                    attempt
                )
                nominal_queries += 1
            elif roll < 0.80:
                scheduler.reset()
                oracle.reset()
                resets += 1
            else:
                assert scheduler.next_attempt() == oracle.s["next_attempt"]
                assert scheduler.remaining() == max(
                    0, max_attempts - oracle.s["next_attempt"]
                )
                assert scheduler.exhausted() is (
                    oracle.s["next_attempt"] >= max_attempts
                )
                state_queries += 1
            assert _model(scheduler) == (
                oracle.s["next_attempt"],
                oracle.s["draws"],
            )
    assert total_operations == 12_500
    # Every path really occurred; the oracle agreement is not a
    # trivial-path artifact.
    assert scheduled > 3_000
    assert refused > 500
    assert capped > 500
    assert jittered > 2_000
    assert resets > 500
    assert nominal_queries > 1_000
    assert state_queries > 1_000


class UncappedScheduler(BackoffScheduler):
    """A deliberately broken scheduler: the nominal grows
    without the cap, so late retries wait far past max_delay."""

    @ensures(
        lambda self, attempt, result, old: _schedule_ok(
            self, attempt, result, old
        )
    )
    def schedule(self, attempt):
        if attempt >= self._max_attempts:
            return None
        # The bug: no cap. Attempt 4 waits 1600 against a cap
        # of 1000, and it only gets worse (clauses 1-2).
        delay = self._base_delay * self._multiplier**attempt
        self._next_attempt = attempt + 1
        return delay


def test_uncapped_growth_caught_by_schedule_clause():
    scheduler = UncappedScheduler(100, 2, 1000, 8)
    assert scheduler.schedule(3) == 800
    with pytest.raises(ContractViolation) as excinfo:
        scheduler.schedule(4)
    assert excinfo.value.clause == "ensures"
    assert "schedule" in excinfo.value.function


class JitterAboveCapScheduler(BackoffScheduler):
    """A deliberately broken scheduler: full jitter drawn
    above the nominal instead of within it, so the delay can
    exceed the cap the caller configured."""

    @ensures(
        lambda self, attempt, result, old: _schedule_ok(
            self, attempt, result, old
        )
    )
    def schedule(self, attempt):
        if attempt >= self._max_attempts:
            return None
        nominal = self._capped_nominal(attempt)
        # The bug: jitter added on top of the nominal rather
        # than drawn within [0, nominal] (clauses 2 and 4).
        delay = nominal + self._rng.randrange(nominal + 1)
        self._draws += 1
        self._next_attempt = attempt + 1
        return delay


def test_jitter_above_cap_caught_by_schedule_clause():
    scheduler = JitterAboveCapScheduler(
        1000, 1, 1000, 8, jitter="full", seed=0
    )
    with pytest.raises(ContractViolation) as excinfo:
        scheduler.schedule(0)
    assert excinfo.value.clause == "ensures"
    assert "schedule" in excinfo.value.function


class ReseedingScheduler(BackoffScheduler):
    """A deliberately broken scheduler: the generator is
    reseeded to its initial state before every draw, so the
    jitter sequence never advances -- every retry draws the
    same first random value, and clients that should spread
    out stay in lockstep."""

    @ensures(
        lambda self, attempt, result, old: _schedule_ok(
            self, attempt, result, old
        )
    )
    def schedule(self, attempt):
        if attempt >= self._max_attempts:
            return None
        nominal = self._capped_nominal(attempt)
        # The bug: reseed before drawing. The value can still
        # land in range; the generator-state half of the clause
        # is what catches it (clauses 4-5).
        self._rng.setstate(self._initial_rng_state)
        delay = self._rng.randrange(nominal + 1)
        self._draws += 1
        self._next_attempt = attempt + 1
        return delay


def test_reseeding_caught_by_schedule_clause():
    scheduler = ReseedingScheduler(
        100, 2, 10_000, 8, jitter="full", seed=42
    )
    # The first draw is honest; the second repeats the first
    # random value instead of advancing the sequence.
    assert scheduler.schedule(0) == 81
    with pytest.raises(ContractViolation) as excinfo:
        scheduler.schedule(1)
    assert excinfo.value.clause == "ensures"
    assert "schedule" in excinfo.value.function


class ResetWithoutReseedScheduler(BackoffScheduler):
    """A deliberately broken scheduler: reset zeroes the
    counters but leaves the generator where it was, so the
    sequence after reset does not repeat the sequence from
    construction."""

    @ensures(lambda self, result, old: _reset_ok(self, result, old))
    def reset(self):
        # The bug: counters reset, generator not restored
        # (clause 6).
        self._next_attempt = 0
        self._draws = 0
        return None


def test_reset_without_reseed_caught_by_reset_clause():
    scheduler = ResetWithoutReseedScheduler(
        100, 2, 10_000, 8, jitter="full", seed=42
    )
    scheduler.schedule(0)
    scheduler.schedule(1)
    with pytest.raises(ContractViolation) as excinfo:
        scheduler.reset()
    assert excinfo.value.clause == "ensures"
    assert "reset" in excinfo.value.function


def test_backoff_scheduler_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "backoff_scheduler.py")
    assert passed, report
    assert "Contracts registered (7)" in report
    assert report.count("PASS  example_") == 8
