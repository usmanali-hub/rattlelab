# debouncer

A trailing-edge debouncer, where emitting on the first signal's schedule because the timer was not restarted — or emitting before the quiet period has elapsed at all — is a contract violation, not a timing bug to find under load.

## The contract, in plain English

Clause by clause:

1. **Fixed quiet period, starting idle:** a new debouncer has nothing pending and its logical clock at 0. The quiet period is at least 1 tick and never changes; every operation carries that as a clause. The clock only moves forward, by `advance`.
2. **Signal supersedes and restarts:** `signal(value)` makes value the pending value with deadline `now + quiet`, returning the deadline. A value already pending is superseded — dropped, counted, and never emitted — and the quiet period restarts from the latest signal, so signals arriving inside the quiet period postpone emission indefinitely. Only the last value can emit, and only after a full quiet period of silence. Superseding is by signal, not by value: signalling the same value again still restarts the period.
3. **Emission exactly at the deadline, exactly once:** `advance(delta)` moves the clock forward and emits the pending value exactly when the clock reaches or passes its deadline. One tick before the deadline nothing emits and the pending value and deadline are untouched; at the deadline tick the latest signalled value emits; however far the clock jumps past the deadline, it emits once, not once per quiet period jumped over. With nothing pending, `advance` emits nothing.
4. **Flush and cancel:** `flush()` emits the pending value immediately, quiet period or not; `cancel()` drops it without emitting. Both return the pending value, or None and change nothing when nothing is pending. Neither moves the clock, and after either, nothing emits at the old deadline.
5. **The deadline window:** a pending value's deadline always lies in `(now, now + quiet]` — still ahead of the clock, because `advance` emits at the deadline rather than leaving a due value pending, and no more than one quiet period out, because it was set by a signal at or before now. Pending value and deadline are set together or None together; values are u64, so None can never be mistaken for a signalled value.
6. **The accounts balance:** `signals_total == emitted_total + superseded_total + cancelled_total + (1 if a value is pending else 0)` at all times. Every signalled value is accounted for exactly once — emitted, superseded, cancelled, or the one pending value. The lifetime counters are part of the model, not decoration: they are what makes that a clause instead of a comment.

Contracts talk about the debouncer through its *model* — the `(now, pending_value, deadline, signals_total, emitted_total, superseded_total, cancelled_total)` tuple — plus `signal_model`, `advance_model`, `flush_model`, and `cancel_model` in `specs/`, never about field layout. Reviewing `signal_model` and `advance_model` is reviewing the contract: if `signal_model` kept the old deadline when a value was already pending, every ensures clause would prove a debouncer that emits on the first signal's schedule instead of after a full quiet period; if `advance_model` emitted before the deadline, every clause would prove a debouncer with no quiet period at all.

## What the proof must show

- The signal case split is whether a value was already pending: superseded counted or not, and in both arms the deadline is `now + quiet` — restarted from the latest signal. There is no keep-the-old-deadline arm in `signal_model` for an implementation to match, so a debouncer that forgets to restart its timer could not discharge the obligation.
- The advance case split is one comparison, `deadline ≤ now + delta`: due, and the value emits once with pending cleared, however large the jump; not due, and only the clock moves, with the deadline still ahead of the new clock and within one quiet period of it. The `≤` is the at-the-deadline-tick clause; a `<` implementation would leave a due value pending and break the deadline window.
- The ghost invariant (`well_formed`: quiet positive, pending and deadline set together with the deadline in `(now, now + quiet]`, accounts balancing) discharges the arithmetic: each operation moves two sides of the accounting identity by the same one — signal grows signals with superseded or pending, emission grows emitted as pending falls — so it is preserved rather than re-established.
- No-overflow rests on the requires clauses: the clock, deadline, and counters are u64, so `signal` requires `now + quiet` and the counters it grows to fit, and `advance` requires `now + delta` to fit. Those bounds are what make the deadline comparison exact instead of wrapping; the contract states them rather than assuming them away.
- There is no list induction anywhere in this project — no scans, no Vec — which is what makes it a state-machine exercise rather than a data-structure one. The obligations are two case splits and bounded arithmetic, and the proof file says so.

## Failure modes and limits

- **Trailing edge only:** nothing emits on the first signal, and there is no maximum wait. A stream of signals arriving inside the quiet period postpones emission forever, by design; a caller that needs a latency bound must `flush()` on its own schedule, which this contract supports but does not schedule.
- **Logical clock, caller-driven:** time moves only when the caller calls `advance`. Nothing here reads a wall clock, sleeps, or fires on its own; mapping ticks to real time, and calling `advance` often enough that emission is not late in wall-clock terms, is the caller's job. Emission is exact in ticks, not in milliseconds.
- **One pending value, latest wins:** intermediate values are dropped, not queued. A caller that needs every value, or the first value of a burst rather than the last, wants a queue or a throttle, not this contract; the superseded counter is how it can tell values were dropped.
- **No thread safety:** signal and advance are separate calls, so two threads sharing a debouncer without a lock can interleave between them. The contract is for one caller at a time, or a lock around each call — the atomicity here is per call, not across threads.
- **Clock and counters are u64 in Rattle:** after 2⁶⁴−1 ticks, or that many lifetime signals, the requires clauses stop admitting operations; the remedy is a new debouncer, since flush and cancel deliberately do not clear the counters. The Python demo's integers are unbounded.

## Layout

- `debouncer.rattle` — `Debouncer`, `new`, `signal`, `advance`, `flush`, `cancel`, `pending`, `deadline`, `now`, `quiet`, with contracts. Quiet period, logical clock, pending value and deadline, and the four lifetime counters.
- `specs/Lib.antt` — `quiet`, `now`, `pending_value`, `deadline`, counters, `pending_count`, `model`, `signal_model`, `advance_result`, `advance_model`, `flush_model`, `cancel_model`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the signal restart arms and the advance due/not-due split.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/debouncer.py` implements this debouncer under contractcheck, checked against an independent oracle (plain dict arithmetic, the pending value a `[value, deadline]` pair in a dict, no shared code) over a seeded property test — 200 trials × 100 random operations (20,000 operations: signals with repeating values, clock advances straddling the deadline, flushes, cancels, and pending queries) at quiet periods 1–5, the deadline window and accounting identity asserted after every operation; the run exercised 7,957 signals of which 4,131 superseded a pending value, 1,691 emissions at the deadline against 4,283 quiet advances, 1,011 flushes that emitted and 992 idle flushes, and 1,018 cancels that dropped a value and 1,006 idle cancels — with two deliberately broken variants, a signal that replaces the value but keeps the original deadline and an advance that emits whenever the clock moves, shown being caught by the signal and advance clauses. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`debouncer.rattle`) | Python (`../../demos/debouncer.py`) |
| --- | --- |
| `specs.model` — (now, pending, deadline, signals, emitted, superseded, cancelled) | `_model(debouncer)` — the same tuple, same order |
| `specs.signal_model` — new value pending, deadline restarted to now + quiet, replaced value superseded | `_signal_ok(...)` ensures clause for `signal` |
| `specs.advance_result` / `specs.advance_model` — emit iff deadline reached, exactly once; otherwise only the clock moves | `_advance_ok(...)` ensures clause for `advance` |
| `specs.flush_model` / `specs.cancel_model` — emit or drop the pending value, idle is the identity, clock unmoved | `_flush_ok(...)` / `_cancel_ok(...)` ensures clauses |
| `specs.well_formed` — quiet positive, deadline in (now, now + quiet], accounts balance | `_well_formed(...)` checked in every ensures clause |
| u64 clock, deadline, and counters — operations require no-overflow headroom | `@requires` clauses bound value and delta to u64 range; Python integers are unbounded, so no headroom clause is needed |

The last row is the honest difference: the Rattle program's clock, deadline, and lifetime counters are u64, so its operations carry no-overflow requires clauses the Python demo does not need. The contract shape — supersede and restart on signal, emit exactly at the deadline and exactly once, flush and cancel accounting, accounts balancing — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/debouncer.py
```
