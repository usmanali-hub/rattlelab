# backoff-scheduler

Deterministic exponential backoff with jitter for retries — where a delay past the cap, a retry past the attempt limit, or a jitter sequence that does not advance is a contract violation, not a thundering herd to find in production.

## The contract, in plain English

Clause by clause:

1. **Nominal growth and cap:** `nominal_delay(a)` is exactly `min(cap, base × multiplier^a)` for every `a >= 0`, is non-decreasing in `a`, and lies in `[0, cap]`. The cap is never exceeded, even at huge attempt numbers: the computation stops at the cap instead of forming `multiplier^a`, so attempt 10,000 returns the cap (or the base, when the multiplier is 1) without overflow or hang.
2. **Bounds:** every delay `schedule()` returns lies in `[0, cap]`.
3. **Exhaustion:** `schedule(attempt)` with `attempt >= max_attempts` returns `None` — the explicit exhausted signal — and changes nothing, next-attempt counter, draw counter, and generator state included. A negative or non-integer attempt is a contract violation, not a clamp.
4. **Jitter ranges:** mode `none` returns the nominal delay exactly and draws nothing. Mode `full` returns a value in `[0, nominal]`; mode `equal` returns a value in `[nominal // 2, nominal]`. Each successful jittered schedule draws exactly once from the seeded generator. Jitter is drawn from within the capped nominal, so a jittered delay can never exceed the cap — or the uncapped delay either.
5. **Determinism:** the same configuration, the same initial generator state, and the same sequence of `schedule()` calls give the same delays, every time. No wall clock and no global random state is read; the only randomness is the seeded generator, advanced exactly as clause 4 states.
6. **Reset:** `reset()` returns the next-attempt counter and the draw counter to 0 and restores the generator to the state it had at construction, so the sequence after a reset repeats the sequence from construction, given the same `schedule()` calls.
7. **Accounting and queries:** `next_attempt()` is one past the last successfully scheduled attempt (0 before any, and after reset); `remaining()` is `max(0, max_attempts - next_attempt())`; `exhausted()` is `next_attempt() >= max_attempts`. Queries — `nominal_delay`, `next_attempt`, `remaining`, `exhausted` — mutate nothing and draw nothing. A bad configuration (base, multiplier, cap, or max attempts below 1, an unknown jitter mode, both a seed and a generator, or a generator without the needed methods) raises at construction.

Contracts talk about the scheduler through its *model* — the `(next_attempt, draws, rng_state)` tuple — plus `nominal_of`, `delay_on_schedule`, and `after_schedule` in `specs/`, never about field layout. Reviewing those definitions is reviewing the contract: if the exhausted arm of `after_schedule` were not the identity, every ensures clause would prove a scheduler that consumes randomness while refusing; if `jitter_low`/`jitter_high` did not bound the draw inside the capped nominal, every clause would prove a scheduler whose jitter can pass the cap.

## What the proof must show

- The nominal recurrence first: `nominal_of` capped at every step equals the closed form `min(cap, base × multiplier^attempt)` (induction on the attempt, splitting on whether the previous nominal reached the cap), is non-decreasing when the multiplier is at least 1, and never exceeds the cap. Attempt 10,000 is the cap arm of that induction, not a computation of `multiplier^10000`.
- The `capped_nominal` loop invariant: the running value is the nominal so far, below the cap, with the remaining attempts still to apply. The early-stop arm — value above `cap / multiplier`, so one more multiplication passes the cap — is where every later attempt becomes the cap. No multiplication in the loop passes the cap, so nothing overflows; the at-most-64-iterations bound (the value at least doubles per step below a u64 cap) is a performance fact, not an obligation.
- The `schedule` case split is the presented attempt against `max_attempts`, then the jitter mode, arm for arm with `delay_on_schedule`/`after_schedule`. Exhausted is the model identity; landed with jitter advances the generator by exactly one `rng_step` and counts exactly one draw. That arm is determinism: result and next state are functions of the old state alone, so a reseeding or double-drawing implementation cannot meet `after_schedule` even when its value lands in range.
- The generator lemmas: `rng_step` of a nonzero state is nonzero (xorshift is a bijection on nonzero states), preserving `well_formed`; `draw_value` below a bound is below the bound by its modulo, which with `jitter_low`/`jitter_high` gives the full and equal ranges.
- No-overflow rests on the requires clauses: `attempt + 1`, the draw counter step, and `nominal + 1` in the full-jitter bound (the constructor requires `cap < u64::MAX`). The contract states those bounds rather than assuming them away.

## Failure modes and limits

- **Jitter quality is only as good as the injected generator:** the contract bounds where a draw lands and that it advances exactly once; it says nothing about how uniform or unpredictable the sequence is. A weak or adversarially seeded generator gives weak jitter inside the stated ranges. In the Rattle program the generator is xorshift64* with modulo reduction, which carries the usual small bias when the bound does not divide 2^64 and is not cryptographic; in the Python demo it is whatever `random.Random` the caller injected.
- **No real sleeping, no clock:** delays are integers in the caller's ticks. Nothing here sleeps, reads wall time, or decides when a retry actually happens; a caller that ignores the returned delay, or sleeps in the wrong unit, is outside the contract. There is also no deadline or total-time budget — `max_attempts` bounds the count of retries, not their summed delay.
- **Determinism cuts both ways:** the same seed and call sequence repeat exactly, which is what makes schedules testable — and what makes two clients seeded alike retry in lockstep. Spreading clients out means seeding them differently; the contract guarantees the sequence, not the spread.
- **Full jitter can return 0:** a full-jitter delay may be zero, retrying immediately. That is the stated range `[0, nominal]`, chosen for spread; callers who need a floor want equal jitter or a larger base, and the contract says so rather than quietly clamping.
- **Attempts are presented, not counted for you:** `schedule(attempt)` refuses only attempts at or beyond the max; presenting attempts out of order draws jitter in call order and moves the sequential pointer to one past the presented attempt. `remaining()`/`exhausted()` report that pointer. A caller that loses track of its attempt number gets the delay for the number it presented.
- **Restart is not covered:** state is in memory. A restarted scheduler starts from its construction seed and counters, so a process that crashes mid-backoff restarts the sequence unless the caller persists the model — counters and generator state — itself.
- **No thread safety:** schedule draws and counts as separate steps, so two threads sharing a scheduler without a lock can interleave draws. The contract is for one caller at a time, or a lock around each call.

## Layout

- `backoff_scheduler.rattle` — `BackoffScheduler`, `new`, `schedule`, `nominal_delay`, `reset`, `next_attempt`, `remaining`, `exhausted`, with contracts. Fixed configuration, counters, seeded generator state with its construction value.
- `specs/Lib.antt` — `next_attempt`, `draws`, `rng_state`, `model`, `nominal_of`, `jitter_low`, `jitter_high`, `rng_step`, `draw_value`, `delay_on_schedule`, `after_schedule`, `after_reset`, `remaining_of`, `exhausted_of`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the nominal recurrence and the determinism arm.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/backoff_scheduler.py` implements this scheduler under contractcheck (7 contract clauses registered, 8 of 8 contract examples passing), checked against an independent oracle (plain arithmetic plus its own `random.Random`, no shared code) over a seeded property test — 50 trials × 250 random operations (12,500 operations: schedules with attempts running past the max, nominal queries, resets, state queries) across per-trial configurations (base, multiplier, cap, max attempts, jitter mode, seed), result and model asserted after every operation — exercising 4,105 successful schedules, 2,779 exhausted refusals, 1,612 schedules at the cap, 2,735 jittered draws, 1,256 resets, 1,808 nominal queries, and 2,552 state queries, with the delay bounds and jitter ranges asserted directly on every landed schedule — with four deliberately broken variants, an uncapped nominal, jitter drawn above the cap, a generator reseeded before every draw, and a reset that does not restore the generator, shown being caught by the schedule and reset clauses. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`backoff_scheduler.rattle`) | Python (`../../demos/backoff_scheduler.py`) |
| --- | --- |
| `specs.model` — (next_attempt, draws, rng_state) | `_model(scheduler)` — (next_attempt, draws), with the injected generator's state checked alongside it in every clause |
| `specs.nominal_of` — the capped recurrence, equal to the closed form | `_capped_nominal` — the same early-stop iteration; the clause helper `_expected_nominal` computes the closed form independently, so the two routes agreeing is checked, attempt 10,000 included |
| `specs.delay_on_schedule` / `after_schedule` — exhausted is the identity; landed draws exactly once and advances the state exactly once | `_schedule_ok` ensures clause replaying the one permitted draw on a copy of the old generator and comparing result, model, and generator state |
| `specs.rng_step` / `draw_value` — xorshift64* state carried in the model | The caller's injected `random.Random` (or one built from `seed`); reset restores its construction state via `getstate`/`setstate` |
| Bounds stated as requires clauses (valid configuration, `cap < u64::MAX`, counter headroom) | Bad configuration raises `ValueError` at construction; a negative or non-integer attempt is a contract violation; the cap may be `2**64 - 1` because Python integers do not overflow |

The generator row is the honest difference: the Rattle program carries an explicit seeded PRNG state, while the Python demo draws from the caller's injected `random.Random`. The contract shape — bounds, jitter ranges, exhaustion changing nothing, determinism from the same initial state, reset restoring that state — is the same in both, but the exact jitter values differ between the two implementations.

## Run the runtime check today

```bash
python -m contractcheck check demos/backoff_scheduler.py
```
