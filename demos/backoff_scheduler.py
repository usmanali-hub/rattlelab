"""Runtime mirror of projects/backoff-scheduler.

The Rattle project's contract: deterministic exponential
backoff with jitter for retries. Delays are integers (the
caller's ticks -- milliseconds, seconds, whatever the caller
sleeps in; this module never sleeps and reads no clock). A
scheduler is configured with a base delay, a multiplier, a
max-delay cap, a max attempt count, a jitter mode -- "none",
"full", or "equal" -- and a seeded random generator injected
by the caller (a ``random.Random`` instance, or a seed to
build one from; never the global generator). The nominal
delay for attempt ``a`` is ``min(cap, base * multiplier**a)``,
computed with an early stop at the cap so attempt 10,000
neither overflows nor hangs. ``schedule(attempt)`` returns the
delay to wait before that retry, or None -- the explicit
exhausted signal -- when the attempt is at or beyond the max,
changing nothing. Jitter is drawn from the capped nominal:
full jitter is uniform in [0, nominal], equal jitter is
uniform in [nominal // 2, nominal], so a jittered delay can
never exceed the cap. Seven clauses state the contract:

1. Nominal growth and cap: nominal_delay(a) is exactly
   min(cap, base * multiplier**a) for every a >= 0, is
   non-decreasing in a, and lies in [0, cap]. The cap is
   never exceeded, even at huge attempt numbers: the
   computation stops at the cap instead of forming
   multiplier**a, so attempt 10,000 returns the cap (or the
   base, when multiplier is 1) without overflow or hang.
2. Bounds: every delay schedule() returns lies in [0, cap].
3. Exhaustion: schedule(attempt) with attempt >= max_attempts
   returns None and changes nothing -- next-attempt counter,
   draw counter, and generator state included. A negative or
   non-integer attempt is a contract violation, not a clamp.
4. Jitter ranges: mode "none" returns the nominal delay
   exactly and draws nothing. Mode "full" returns a value in
   [0, nominal]; mode "equal" returns a value in
   [nominal // 2, nominal]. Each successful jittered schedule
   draws exactly once from the injected generator.
5. Determinism: the same configuration, the same initial
   generator state, and the same sequence of schedule() calls
   give the same delays, every time. No wall clock and no
   global random state is read; the only randomness is the
   injected generator, advanced exactly as clause 4 states.
6. Reset: reset() returns the next-attempt counter and the
   draw counter to 0 and restores the injected generator to
   the state it had at construction, so the sequence after a
   reset repeats the sequence from construction, given the
   same schedule() calls.
7. Accounting and queries: next_attempt() is one past the
   last successfully scheduled attempt (0 before any, and
   after reset); remaining() is max(0, max_attempts -
   next_attempt()); exhausted() is next_attempt() >=
   max_attempts. Queries -- nominal_delay, next_attempt,
   remaining, exhausted -- mutate nothing and draw nothing.
   A bad configuration (base, multiplier, cap, or max
   attempts below 1, an unknown jitter mode, both a seed and
   a generator, or a generator without the needed methods)
   raises at construction.

This module states the same contract with contractcheck
decorators, in terms of the scheduler's model -- (next
attempt, draws) plus the injected generator's state -- and
checks it at run time. One honest difference: the Python
demo draws from the caller's injected ``random.Random``,
while the Rattle program carries an explicit seeded PRNG
state in its model; the contract shape -- bounds, jitter
ranges, exhaustion, determinism from the same initial state,
reset restoring that state -- is the same in both, but the
exact jitter values differ between the two implementations.
Runtime checking covers the executions tried; the Rattle
proof would cover all inputs.

Run the checker:  python -m contractcheck check demos/backoff_scheduler.py
"""

import copy
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ContractViolation, ensures, requires

U64_MAX = 2**64 - 1

JITTER_MODES = ("none", "full", "equal")


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _model(scheduler):
    """The scheduler's model -- the contract's vocabulary:
    (next_attempt, draws). The configuration is fixed at
    construction and the injected generator's state is checked
    alongside the model in the clauses, since determinism and
    reset are statements about that state."""
    return (scheduler._next_attempt, scheduler._draws)


def _expected_nominal(scheduler, attempt):
    """The nominal delay from the plain-English clause, in
    closed form: min(cap, base * multiplier**attempt). The
    attempt >= 64 arm is exact, not an approximation: with
    base >= 1 and multiplier >= 2, base * multiplier**64 is at
    least 2**64, above every u64 cap, so the cap governs. The
    implementation computes the same value iteratively with an
    early stop; the two routes agreeing is part of what the
    clauses check."""
    base = scheduler._base_delay
    multiplier = scheduler._multiplier
    cap = scheduler._max_delay
    if base >= cap:
        return cap
    if multiplier == 1:
        return base
    if attempt >= 64:
        return cap
    return min(cap, base * multiplier**attempt)


def _well_formed(scheduler):
    """The invariant every state must satisfy: a valid
    configuration, counters in range, and a generator state
    captured at construction to reset to."""
    return (
        1 <= scheduler._base_delay <= U64_MAX
        and 1 <= scheduler._multiplier <= U64_MAX
        and 1 <= scheduler._max_delay <= U64_MAX
        and 1 <= scheduler._max_attempts <= U64_MAX
        and scheduler._jitter in JITTER_MODES
        and 0 <= scheduler._next_attempt <= U64_MAX
        and 0 <= scheduler._draws <= U64_MAX
        and scheduler._initial_rng_state is not None
    )


def _schedule_ok(scheduler, attempt, result, old):
    old_model = _model(old.self)
    if attempt >= scheduler._max_attempts:
        # Exhausted: the explicit None signal, and nothing
        # changes -- counters and generator state included
        # (clause 3).
        return (
            result is None
            and _model(scheduler) == old_model
            and scheduler._rng.getstate()
            == old.self._rng.getstate()
            and _well_formed(scheduler)
        )
    nominal = _expected_nominal(scheduler, attempt)
    # Replay the one permitted draw on a copy of the old
    # generator: the result must be exactly that draw mapped
    # into the mode's range, and the live generator must have
    # advanced exactly that once (clauses 4 and 5). A scheduler
    # that reseeds, draws twice, or draws from elsewhere fails
    # here even if its value happens to land in range.
    replay = copy.deepcopy(old.self._rng)
    if scheduler._jitter == "none":
        expected_result = nominal
        expected_draws = old_model[1]
    elif scheduler._jitter == "full":
        expected_result = replay.randrange(nominal + 1)
        expected_draws = old_model[1] + 1
    else:  # equal
        half = nominal // 2
        expected_result = half + replay.randrange(
            nominal - half + 1
        )
        expected_draws = old_model[1] + 1
    return (
        result == expected_result
        and 0 <= result <= scheduler._max_delay
        and _model(scheduler) == (attempt + 1, expected_draws)
        and scheduler._rng.getstate() == replay.getstate()
        and _well_formed(scheduler)
    )


def _nominal_ok(scheduler, attempt, result, old):
    # The closed-form nominal, and asking changes nothing:
    # model and generator state are the old ones (clauses 1
    # and 7).
    return (
        result == _expected_nominal(scheduler, attempt)
        and 0 <= result <= scheduler._max_delay
        and _model(scheduler) == _model(old.self)
        and scheduler._rng.getstate()
        == old.self._rng.getstate()
    )


def _reset_ok(scheduler, result, old):
    # Back to attempt 0 with no draws taken and the generator
    # restored to its construction state, so the sequence
    # repeats (clause 6).
    return (
        result is None
        and _model(scheduler) == (0, 0)
        and scheduler._rng.getstate()
        == scheduler._initial_rng_state
        and _well_formed(scheduler)
    )


def _next_attempt_ok(scheduler, result, old):
    return (
        result == _model(old.self)[0]
        and _model(scheduler) == _model(old.self)
        and scheduler._rng.getstate()
        == old.self._rng.getstate()
    )


def _remaining_ok(scheduler, result, old):
    return (
        result
        == max(0, scheduler._max_attempts - _model(old.self)[0])
        and _model(scheduler) == _model(old.self)
        and scheduler._rng.getstate()
        == old.self._rng.getstate()
    )


def _exhausted_ok(scheduler, result, old):
    return (
        result is (_model(old.self)[0] >= scheduler._max_attempts)
        and _model(scheduler) == _model(old.self)
        and scheduler._rng.getstate()
        == old.self._rng.getstate()
    )


def _check_config(name, value):
    if not _is_int(value) or not 1 <= value <= U64_MAX:
        raise ValueError(
            f"{name} must be an integer in [1, 2**64 - 1], "
            f"got {value!r}"
        )


class BackoffScheduler:
    """Deterministic exponential backoff with jitter.

    schedule(attempt) returns the integer delay before retry
    number ``attempt`` (0-based), or None when attempt is at
    or beyond max_attempts. The nominal delay is
    min(max_delay, base_delay * multiplier**attempt); jitter
    "none" returns it exactly, "full" draws uniformly from
    [0, nominal], and "equal" draws uniformly from
    [nominal // 2, nominal], each draw from the injected
    generator (``rng``, a random.Random, or one built from
    ``seed``; default seed 0). reset() restores the counters
    and the generator to their construction state. This
    module never sleeps and reads no clock: sleeping for the
    returned delay is the caller's job.
    """

    def __init__(
        self,
        base_delay,
        multiplier,
        max_delay,
        max_attempts,
        jitter="none",
        seed=None,
        rng=None,
    ):
        _check_config("base_delay", base_delay)
        _check_config("multiplier", multiplier)
        _check_config("max_delay", max_delay)
        _check_config("max_attempts", max_attempts)
        if jitter not in JITTER_MODES:
            raise ValueError(
                f"jitter must be one of {JITTER_MODES}, "
                f"got {jitter!r}"
            )
        if seed is not None and rng is not None:
            raise ValueError(
                "pass a seed or an rng, not both: which "
                "generator state the schedule is deterministic "
                "from must be unambiguous"
            )
        if rng is None:
            rng = random.Random(0 if seed is None else seed)
        for method in ("randrange", "getstate", "setstate"):
            if not callable(getattr(rng, method, None)):
                raise ValueError(
                    f"rng must provide {method}() so draws are "
                    f"seeded, replayable, and resettable; got "
                    f"{rng!r}"
                )
        self._base_delay = base_delay
        self._multiplier = multiplier
        self._max_delay = max_delay
        self._max_attempts = max_attempts
        self._jitter = jitter
        self._rng = rng
        # The state reset() restores: determinism is from this
        # state, whatever sequence of calls follows.
        self._initial_rng_state = rng.getstate()
        self._next_attempt = 0
        self._draws = 0

    def _capped_nominal(self, attempt):
        """min(cap, base * multiplier**attempt), computed by
        multiplying with an early stop at the cap. With
        multiplier >= 2 the value at least doubles each step,
        so the loop runs at most 64 times however large the
        attempt; multiplier 1 and base at or above the cap are
        settled before the loop. Attempt 10,000 neither forms
        multiplier**10000 nor hangs (clause 1)."""
        base = self._base_delay
        multiplier = self._multiplier
        cap = self._max_delay
        if base >= cap:
            return cap
        if multiplier == 1:
            return base
        value = base
        remaining = attempt
        while remaining > 0:
            if value > cap // multiplier:
                # One more multiplication passes the cap, and
                # every later attempt is capped too.
                return cap
            value *= multiplier
            remaining -= 1
        return value

    @requires(lambda self, attempt: _is_int(attempt) and attempt >= 0)
    @ensures(
        lambda self, attempt, result, old: _schedule_ok(
            self, attempt, result, old
        )
    )
    def schedule(self, attempt):
        """The delay before retry ``attempt`` (0-based), or
        None -- changing nothing -- when the attempt is at or
        beyond max_attempts. Jitter, when configured, is drawn
        once from the injected generator, in call order."""
        if attempt >= self._max_attempts:
            return None
        nominal = self._capped_nominal(attempt)
        if self._jitter == "none":
            delay = nominal
        elif self._jitter == "full":
            delay = self._rng.randrange(nominal + 1)
        else:  # equal
            half = nominal // 2
            delay = half + self._rng.randrange(nominal - half + 1)
        # Counters move only after the draw has succeeded, so a
        # failing generator leaves the scheduler unchanged.
        if self._jitter != "none":
            self._draws += 1
        self._next_attempt = attempt + 1
        return delay

    @ensures(
        lambda self, attempt, result, old: _nominal_ok(
            self, attempt, result, old
        )
    )
    def nominal_delay(self, attempt):
        """The capped nominal delay for ``attempt`` before
        jitter. Pure: draws nothing, changes nothing, and is
        defined for every attempt >= 0, exhausted or not."""
        if not _is_int(attempt) or attempt < 0:
            raise ValueError(
                f"attempt must be an integer >= 0, got {attempt!r}"
            )
        return self._capped_nominal(attempt)

    @ensures(
        lambda self, result, old: _reset_ok(self, result, old)
    )
    def reset(self):
        """Back to attempt 0: counters zeroed and the injected
        generator restored to its construction state, so the
        same schedule() calls repeat the same delays."""
        self._rng.setstate(self._initial_rng_state)
        self._next_attempt = 0
        self._draws = 0
        return None

    @ensures(
        lambda self, result, old: _next_attempt_ok(
            self, result, old
        )
    )
    def next_attempt(self):
        """One past the last successfully scheduled attempt;
        0 before any schedule and after reset. Pure."""
        return self._next_attempt

    @ensures(
        lambda self, result, old: _remaining_ok(
            self, result, old
        )
    )
    def remaining(self):
        """Attempts left in sequential use:
        max(0, max_attempts - next_attempt()). Pure."""
        return max(0, self._max_attempts - self._next_attempt)

    @ensures(
        lambda self, result, old: _exhausted_ok(
            self, result, old
        )
    )
    def exhausted(self):
        """Whether sequential use has reached max_attempts.
        Pure. (schedule() refuses by the presented attempt,
        clause 3; this reports the sequential pointer.)"""
        return self._next_attempt >= self._max_attempts


def example_no_jitter_sequence_grows_then_caps():
    scheduler = BackoffScheduler(100, 2, 1000, 8)
    delays = [scheduler.schedule(attempt) for attempt in range(8)]
    if delays != [100, 200, 400, 800, 1000, 1000, 1000, 1000]:
        return False
    return (
        scheduler.next_attempt() == 8
        and scheduler.remaining() == 0
        and scheduler.exhausted() is True
    )


def example_full_jitter_within_nominal_and_cap():
    scheduler = BackoffScheduler(
        100, 2, 1000, 12, jitter="full", seed=20261229
    )
    for attempt in range(12):
        nominal = scheduler.nominal_delay(attempt)
        delay = scheduler.schedule(attempt)
        # Full jitter: somewhere in [0, nominal], so never
        # above the cap either.
        if delay is None or not 0 <= delay <= nominal <= 1000:
            return False
    return scheduler._draws == 12


def example_equal_jitter_at_least_half_nominal():
    scheduler = BackoffScheduler(
        100, 2, 1000, 12, jitter="equal", seed=20261229
    )
    for attempt in range(12):
        nominal = scheduler.nominal_delay(attempt)
        delay = scheduler.schedule(attempt)
        # Equal jitter keeps at least half the nominal delay:
        # retries spread out, but never collapse to near-zero.
        if delay is None or not nominal // 2 <= delay <= nominal:
            return False
    return scheduler._draws == 12


def example_exhausted_returns_none_and_changes_nothing():
    scheduler = BackoffScheduler(
        100, 2, 1000, 3, jitter="full", seed=7
    )
    for attempt in range(3):
        if scheduler.schedule(attempt) is None:
            return False
    before = (_model(scheduler), scheduler._rng.getstate())
    # At and beyond the max: the explicit exhausted signal,
    # and no counter or generator state moves.
    if scheduler.schedule(3) is not None:
        return False
    if scheduler.schedule(10_000) is not None:
        return False
    return before == (_model(scheduler), scheduler._rng.getstate())


def example_same_seed_same_sequence():
    def run(seed):
        scheduler = BackoffScheduler(
            50, 3, 5000, 10, jitter="equal", seed=seed
        )
        return [scheduler.schedule(a) for a in range(10)]

    # Determinism is from the seed and the call sequence: two
    # schedulers, one sequence. No clock, no global random.
    return run(42) == run(42)


def example_reset_repeats_the_sequence():
    scheduler = BackoffScheduler(
        50, 3, 5000, 10, jitter="full", seed=42
    )
    first = [scheduler.schedule(a) for a in range(10)]
    scheduler.reset()
    if scheduler.next_attempt() != 0 or scheduler._draws != 0:
        return False
    second = [scheduler.schedule(a) for a in range(10)]
    return first == second


def example_huge_attempt_caps_without_overflow():
    scheduler = BackoffScheduler(
        100, 2, 1000, 20_000, jitter="full", seed=1
    )
    # Attempt 10,000: the nominal is the cap, computed by
    # stopping at the cap -- multiplier**10000 is never formed.
    if scheduler.nominal_delay(10_000) != 1000:
        return False
    delay = scheduler.schedule(10_000)
    if delay is None or not 0 <= delay <= 1000:
        return False
    # Multiplier 1 never grows, at any attempt.
    flat = BackoffScheduler(100, 1, 1000, 20_000)
    return (
        flat.nominal_delay(10_000) == 100
        and flat.schedule(10_000) == 100
    )


def example_random_operations_match_oracle():
    # Independent oracle: the contract as plain arithmetic plus
    # its own random.Random with the same seed, written from
    # the plain-English clauses. The nominal is the closed form
    # min(cap, base * multiplier**attempt); attempts here stay
    # small, so the power is safe to form. No shared code with
    # the implementation.
    rng = random.Random(20261229)
    for _trial in range(25):
        base = rng.randrange(1, 21)
        multiplier = rng.randrange(1, 4)
        cap = rng.randrange(5, 201)
        max_attempts = rng.randrange(1, 13)
        jitter = rng.choice(JITTER_MODES)
        seed = rng.randrange(0, 1_000_000)
        scheduler = BackoffScheduler(
            base,
            multiplier,
            cap,
            max_attempts,
            jitter=jitter,
            seed=seed,
        )
        oracle_rng = random.Random(seed)
        oracle = {"next_attempt": 0, "draws": 0}

        def oracle_nominal(attempt):
            return min(cap, base * multiplier**attempt)

        for _ in range(80):
            attempt = rng.randrange(0, max_attempts + 3)
            roll = rng.random()
            if roll < 0.55:
                if attempt >= max_attempts:
                    expected = None
                else:
                    nominal = oracle_nominal(attempt)
                    if jitter == "none":
                        expected = nominal
                    elif jitter == "full":
                        expected = oracle_rng.randrange(nominal + 1)
                        oracle["draws"] += 1
                    else:
                        half = nominal // 2
                        expected = half + oracle_rng.randrange(
                            nominal - half + 1
                        )
                        oracle["draws"] += 1
                    oracle["next_attempt"] = attempt + 1
                if scheduler.schedule(attempt) != expected:
                    return False
            elif roll < 0.70:
                if scheduler.nominal_delay(attempt) != oracle_nominal(
                    attempt
                ):
                    return False
            elif roll < 0.80:
                scheduler.reset()
                oracle_rng = random.Random(seed)
                oracle = {"next_attempt": 0, "draws": 0}
            else:
                if scheduler.next_attempt() != oracle["next_attempt"]:
                    return False
                if scheduler.remaining() != max(
                    0, max_attempts - oracle["next_attempt"]
                ):
                    return False
                if scheduler.exhausted() is not (
                    oracle["next_attempt"] >= max_attempts
                ):
                    return False
            if _model(scheduler) != (
                oracle["next_attempt"],
                oracle["draws"],
            ):
                return False
    return True
