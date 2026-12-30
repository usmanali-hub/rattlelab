# hysteresis-switch

A threshold switch with separate on and off thresholds (a Schmitt trigger) for alerting and control — where an alert that flaps on every sample near one threshold is a contract violation, not noise to filter downstream.

## The contract, in plain English

Clause by clause:

1. **Valid band:** construction requires integer thresholds with `on_threshold > off_threshold` and a boolean initial state; equal or swapped thresholds (`on <= off`) are rejected at construction, never silently repaired. `band_width()` is `on_threshold - off_threshold`, at least 1, and the thresholds never change after construction.
2. **Outer crossings decide:** `update(value)` with `value >= on_threshold` returns True, and with `value <= off_threshold` returns False, whatever the prior state was. The boundary values themselves cross: reaching the on threshold turns on, falling to the off threshold turns off.
3. **No flapping inside the band:** `update(value)` with `off_threshold < value < on_threshold` returns the prior state unchanged. A signal oscillating anywhere inside the band — the case that makes a single-threshold alert flap on every sample — causes zero transitions, from either starting state, for as long as it stays inside.
4. **Transitions only on crossings, counted exactly:** the state changes if and only if the switch was off and the value reached the on threshold, or was on and the value fell to the off threshold. Each update counts exactly one sample; the transition count rises by exactly one on a change and not at all otherwise, so transitions never exceed samples, transitions alternate direction, and repeating the same value never re-transitions.
5. **History only through state, and monotonic crossings:** the output of `update` is a function of the prior state, the value, and the fixed thresholds alone — no clock, no randomness, no memory of earlier values beyond the state they left. The same configuration, initial state, and input sequence give the same output sequence. A non-decreasing input sequence makes at most one on-transition and no off-transition after it (at most one transition in all from an off start), so a monotone sweep from at or below the off threshold to at or above the on threshold ends on with exactly one on-transition; non-increasing sequences are symmetric.
6. **Initial state and reset:** a new switch is in its initial state with zero samples and zero transitions, before any value is seen — the in-band answer at startup is the initial state, defined, not a guess. `reset()` restores the initial state and zeroes both counters, thresholds untouched, so replaying the same input sequence after a reset repeats the same outputs.
7. **Queries and classification:** `is_on()` is the current state, `counts()` is `(samples, transitions)`, and `classify(value)` is True at or above the on threshold, False at or below the off threshold, and None strictly inside the band — what an outer crossing would decide, without deciding it. Queries mutate nothing. A non-integer value to `update` is a contract violation and changes nothing; to `classify` it raises `ValueError` and changes nothing.

Contracts talk about the switch through its *model* — the `(on, samples, transitions)` tuple — plus `next_state`, `after_update`, and `after_reset` in `specs/`, never about field layout. Reviewing those definitions is reviewing the contract: if the middle arm of `next_state` were not the prior state, every ensures clause would prove a switch that decides inside the band — a single-threshold switch with extra steps; if the outer arms consulted the thresholds swapped, every clause would prove a switch that turns on inside the band and whose band protects nothing.

## What the proof must show

- The region split first: with `off < on` from `well_formed`, no value is both at-or-above the on threshold and at-or-below the off threshold, and the in-band region is exactly the complement of the two outer regions, boundaries included. This makes the `next_state` case split exhaustive and unambiguous.
- The band identity: `next_state` on an in-band value is the prior state by definition, and composed over a sequence (induction on the sequence) any run of in-band values leaves the state unchanged with zero transitions, from either start. This is the no-flapping clause; a single-threshold switch cannot state it, because its decision function has no identity region.
- Transition accounting: the counter in `after_update` rises exactly when the decided state differs from the prior state, which by the region split is exactly an on-crossing from off or an off-crossing from on. Transitions alternate direction, never exceed samples, and repeating one value transitions at most once.
- The monotonic sweep lemma (induction on the sequence): in a non-decreasing sequence an off-transition needs a value at or below `off` and an on-transition a value at or above `on > off`, so every off-transition precedes every on-transition, and two transitions of the same direction would need one of the other direction between them. Hence at most one of each, no off after on, and a sweep across the whole band ends on with exactly one on-transition.
- Determinism is `after_update` being a function of the model, the fixed thresholds, and the value alone: equal starting models fed equal sequences stay equal. No-overflow rests on the requires clauses: sample-counter headroom in `update`, and the threshold bounds in `new` that keep `on - off` inside an i64.

## Failure modes and limits

- **Band width is a trade-off the contract does not choose:** too narrow and noise that crosses both thresholds still flaps the output; too wide and the switch answers late, or never — a signal that peaks inside the band never turns it on, however long it stays there. The contract guarantees no flapping *inside* the band; picking a band wider than the noise and narrower than the signal is the caller's engineering.
- **One outer sample flips it:** there is no debounce, dwell time, or sample count here. A single spike to the on threshold turns the switch on immediately, and a single dip to the off threshold turns it off. Callers who need time-based filtering compose it outside; hysteresis alone only removes in-band flapping.
- **Sampling can miss crossings:** the switch sees the samples it is fed. A signal that crosses the on threshold and falls back between two samples is invisible, and the state answers for the sampled sequence, not the underlying signal.
- **A stuck sensor holds the state:** if the feed stops or freezes inside the band, the switch keeps its last state indefinitely — there is no staleness timeout. `counts()` lets a caller notice that samples stopped arriving; acting on it is the caller's job.
- **The initial state can be wrong for the process:** before the first outer crossing, in-band samples answer with the configured initial state, which is defined but may not match the plant. A caller who cannot tolerate a wrong startup answer must feed an outer value first or choose the initial state as the safe one.
- **Integers in the caller's units:** float sensors must be scaled and rounded before calling, and rounding exactly at a threshold is the caller's decision — a value that rounds up to the on threshold crosses. Thresholds are fixed at construction; retuning means a new switch (and a fresh initial state), not a mutation.
- **Restart is not covered:** state is in memory. A restarted switch starts from its initial state with zeroed counters, so a process that crashes while on comes back answering with the initial state until the next outer crossing, unless the caller persists the model itself.
- **No thread safety:** update decides, counts, and stores as separate steps, so two threads feeding one switch without a lock can interleave samples. The contract is for one caller at a time, or a lock around each call.

## Layout

- `hysteresis_switch.rattle` — `HysteresisSwitch`, `new`, `update`, `classify`, `reset`, `is_on`, `counts`, `band_width`, with contracts. Fixed thresholds and initial state, current state, sample and transition counters.
- `specs/Lib.antt` — `state`, `samples`, `transitions`, `model`, `next_state`, `classify_value`, `after_update`, `after_reset`, `band_width_of`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the band-identity and monotonic-sweep inductions.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/hysteresis_switch.py` implements this switch under contractcheck (7 contract clauses registered, 8 of 8 contract examples passing), checked against an independent oracle (the three region rules over a plain dict, no shared code) over a seeded property test — 12,500 random input sequences of 6–14 samples each (124,988 samples) across per-sequence configurations (off threshold, band width with width 1 included, initial state), values drawn from inside the band, at and beyond each outer threshold, and uniformly across the range, output and model asserted after every sample and every in-band sample asserted to hold the prior state — exercising 37,745 transitions (18,842 on, 18,903 off), 49,833 in-band samples with zero transitions among them, 75,155 outer samples, and 11,958 sequences with at least one transition, 6,206 of them ending on — with two deliberately broken variants, a single-threshold switch deciding at the band's midpoint and a switch consulting the thresholds swapped, shown being caught by the update clause. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`hysteresis_switch.rattle`) | Python (`../../demos/hysteresis_switch.py`) |
| --- | --- |
| `specs.model` — (on, samples, transitions) | `_model(switch)` — the same tuple, with thresholds and initial state checked alongside it in every clause |
| `specs.next_state` — outer arms decide, middle arm is the prior state | `_expected_next` — the same three regions; the update clause compares result, model, and counters against it on every sample |
| `specs.classify_value` — Some(true) / Some(false) / None by region | `classify` — True / False / None, pure, with the clause asserting the model is unchanged |
| Bounds stated as requires clauses (off < on, thresholds bounded so the band width fits an i64, sample headroom) | Equal or swapped thresholds raise `ValueError` at construction; a non-integer value is a contract violation; thresholds and values of any magnitude work because Python integers do not overflow |

The integer row is the honest difference: the Rattle program carries i64 thresholds and values with the band width kept inside an i64 by the constructor bounds, while the Python demo's integers are unbounded. The contract shape — outer crossings decide, the band holds the state, transitions counted exactly, reset restoring the defined initial state — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/hysteresis_switch.py
```
