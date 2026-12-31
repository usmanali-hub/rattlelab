# sliding-window-counter

An exact count of the events in the last N time units — a timestamp list, no buckets, no approximation — for rate limits and alerting windows, where an event counted one tick past its expiry, or resurrected by a backwards clock, is a contract violation, not a rounding choice to tune downstream.

## The contract, in plain English

Clause by clause:

1. **Exact window membership:** the window size N is an integer of at least 1, fixed at construction. Time is an injected clock — a callable returning an integer tick in the Python demo, a reading argument in the Rattle program — never the wall clock unless the caller passes one. The window at reading `now` is the half-open interval `(now - N, now]`: an event at `now` itself counts, an event at exactly `now - N` does not, and after every operation the stored timestamps are exactly the accepted events inside the window, in non-decreasing order. `count()` is their number, so the window always spans exactly N ticks of events.
2. **Recording at the current time:** `record()` accepts an event at the current clock reading and returns the new count, exactly one more than the count at that same reading just before recording. If the clock jumped since the last operation, expiry is applied first; the +1 is measured at the new reading, not against a stale count. `total_recorded()` rises by exactly one too.
3. **Bounds and accounting:** `0 <= count() <= total_recorded()` at all times. The total counts accepted events since construction or the last reset — `record()` and accepted `record_at()` calls — and nothing else; a rejected late or future event adds to neither count nor total.
4. **Advancing time never adds:** moving the clock forward with no new events never increases the count. After the move, `count()` is exactly the accepted events in the new window `(now - N, now]`, the total is unchanged, and an unchanged reading changes nothing. Expiry is lazy between operations — the stored list is pruned when an operation next observes the clock — but every observing operation prunes before answering, so an expired event is never counted.
5. **Expiry at exactly t + N:** an event recorded at tick t counts at every reading `now` with `t <= now < t + N` and is excluded at `now == t + N`, where it sits exactly on the excluded left edge, and at every reading after. One tick before expiry it still counts; there is no grace tick and no early drop.
6. **Late and out-of-order events:** `record_at(timestamp)` accepts the event exactly when `now - N < timestamp <= now`, returning True; the count at that reading and the total each rise by exactly one, and the timestamp is stored in timestamp order, so arrival order never affects the count or the expiry — a late event expires ten ticks after its own timestamp, not after its arrival. A timestamp at or before `now - N` is already expired and a timestamp after `now` is in the future; both return False and change no event and no total. A non-integer timestamp raises `ValueError` and changes nothing.
7. **Clock backwards, queries, and reset:** a clock reading behind the last observed reading is rejected — the operation raises `ValueError` (returns None in the Rattle program) and the internal state (events, total, last observed reading) is unchanged, so no expired event can be resurrected by turning the clock back. A non-integer reading is rejected the same way. `count()` and `now()` observe the clock and prune; `total_recorded()` and `window_size()` are pure and never consult it. `reset()` clears the events and the total and re-baselines the last observed reading to the current reading, even a backwards one — with the history gone there is nothing to resurrect — while a non-integer reading makes `reset()` raise and change nothing. Construction rejects a non-integer window, a window below 1, a non-callable clock, and a clock whose first reading is not an integer.

Contracts talk about the counter through its *model* — the `(now, stored timestamps, total_recorded)` tuple — plus `in_window_at`, `kept_at`, `insert_sorted`, `after_record`, `after_record_at`, and `after_observe` in `specs/`, never about field layout. Reviewing those definitions is reviewing the contract: if the left inequality in `in_window_at` were `<=` where it is `<`, every ensures clause would prove a counter whose window spans N + 1 ticks and whose events live one tick too long; if `kept_at` kept stamps past the right edge, a future event would count before it happens.

## What the proof must show

- The prune first: `kept_at` returns a sublist of its input, order kept, of exactly the stamps in `(reading - N, reading]` (induction on the stored list). Its length never exceeds the input length, which is the count bound against the total, and pruning a sorted list keeps it sorted with every kept stamp in-window at the new reading.
- Advancing time: for readings r1 <= r2, `kept_at` at r2 is a sublist of `kept_at` at r1 on the same list (induction), because the interval only loses stamps at its left edge as the reading grows and every stored stamp is at most the last observed reading. Hence the count after a later reading is at most the count before it — clause 4 — and an unchanged reading prunes nothing.
- Expiry exactness is the definition read from the stamp's side: a stamp t is in the window at reading r exactly when `t <= r < t + N`, by rearranging `r - N < t`. At `r == t + N` the stamp is on the excluded left edge; at `r == t + N - 1` it still counts. No induction needed.
- Late insertion: `insert_sorted` into a sorted list gives a sorted list holding the old stamps plus the new one (induction), so an accepted late event raises the count by exactly one and expires on its own timestamp regardless of arrival order; the rejected arms — at or before the left edge, after the reading, backwards clock — return before any event or total changes.
- No-overflow rests on the requires clauses: window and reading bounds keep `now - N` inside an i64, and `record`/`record_at` require total headroom for the increment. The scans stop at the Vec's length, so there is no index obligation beyond that.

## Failure modes and limits

- **Exactness costs memory:** this is a timestamp list, not buckets, so the granularity error is exactly zero — no event is ever counted early, late, or approximately — but storage is one timestamp per event inside the window. A window holding a million events stores a million timestamps; a burst at one tick is stored in full. Bucketed counters trade that memory for boundary error; this contract refuses the trade, and callers with unbounded event rates must bound the rate or choose a different structure.
- **The clock is trusted:** the counter believes the injected clock. A clock that jumps forward expires everything at once; a clock that stalls keeps events counted past their real age; tick granularity is the caller's — events between ticks are rounded to a tick by the caller, and rounding at the left edge decides inclusion. A backwards clock stalls every observing operation with an error until it catches up to the last observed reading or the caller resets; there is no clamping, by design, because clamping would silently extend every event's life.
- **Late events only inside the window:** an event arriving after its timestamp has left the window is rejected, not backfilled, and there is no way to correct or delete an accepted event. Callers who need audit-grade history keep it elsewhere; this counter answers only the last N ticks.
- **No deduplication:** every accepted `record()` counts, including a retry of the same real-world event. Idempotency keys, if needed, belong to the caller.
- **One counter, one stream:** there are no per-key windows. A rate limit per user is one counter per user, and the memory limit above multiplies accordingly; idle counters hold their in-window timestamps until an operation observes the clock and prunes them, so a caller sweeping many keys should expect expiry work on first touch after a quiet period, not in the background.
- **Count, not rate:** the answer is events in the last N ticks. Dividing by N for a per-tick rate, and choosing N, are the caller's engineering; a short window answers noisily and a long one answers late, and the contract guarantees exactness for the N chosen, not that N was chosen well.
- **Restart is not covered:** state is in memory. A restarted counter starts empty at the clock's then-current reading, so events from before the restart never count, unless the caller persists the model itself.
- **No thread safety:** observing the clock, pruning, and storing are separate steps, so two threads recording into one counter without a lock can interleave. The contract is for one caller at a time, or a lock around each call.

## Layout

- `sliding_window_counter.rattle` — `SlidingWindowCounter`, `new`, `record`, `record_at`, `count`, `total_recorded`, `now`, `window_size`, `reset`, with contracts, plus the `kept` prune and `placed` insertion helpers. Fixed window, last observed reading, sorted stored timestamps, total recorded.
- `specs/Lib.antt` — `window`, `now`, `total_recorded`, `events`, `model`, `in_window_at`, `kept_at`, `insert_sorted`, `sorted`, `all_in_window`, `after_record`, `after_record_at`, `after_observe`, `after_reset`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the prune-sublist, advancing-time monotonicity, and sorted-insertion inductions.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/sliding_window_counter.py` implements this counter under contractcheck (7 contract clauses registered, 8 of 8 contract examples passing), checked against an independent oracle (every accepted timestamp ever, in a plain list, counted by scanning for `(now - N, now]` — the naive definition, no pruning, no shared code) over a seeded property test — 50 trials × 250 random operations (12,500 operations: records, late and future `record_at` stamps straddling both edges, clock advances, backwards-clock attempts, pure queries, and resets) at windows 1–20 from negative and positive starts, model asserted after every operation — exercising 4,236 records, 1,830 accepted late events, 796 too-late and 607 future rejections, 3,069 clock advances dropping 3,529 events by expiry, 681 backwards-clock rejections with the model unchanged, 630 resets, and a maximum count of 21 — with three deliberately broken variants, a counter keeping the excluded left edge, a counter that never expires, and a counter accepting already-expired late events, shown being caught by the count and record_at clauses. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`sliding_window_counter.rattle`) | Python (`../../demos/sliding_window_counter.py`) |
| --- | --- |
| `specs.model` — (now, stored timestamps, total) | `_model(counter)` — the same tuple, with the fixed window checked alongside it in every clause |
| `specs.kept_at` — stamps in `(reading - N, reading]`, left edge excluded | `_in_window` / `_sync` — the same half-open interval; the count clause compares result, stored list, and total against it on every observation |
| Clock reading as an argument; a backwards reading returns None and changes nothing | Clock injected as a callable, read once per observing operation; a backwards or non-integer reading raises `ValueError` and changes nothing |
| `record_at` returns `Option<bool>`: None backwards, Some(true/false) accepted or rejected | `record_at` raises on a backwards clock, returns True/False accepted or rejected, raises `ValueError` on a non-integer timestamp |
| Bounds stated as requires clauses (window at least 1, readings bounded so `now - N` fits an i64, total headroom) | Window below 1 or non-integer raises `ValueError` at construction; ticks and window sizes of any magnitude work because Python integers do not overflow |

The clock row is the honest difference in shape: the Rattle program takes each reading as an argument and reports a backwards one as None, while the Python demo injects the clock as a callable — the monotonic-id precedent — and raises. The integer row is the honest difference in range. The contract shape — the half-open window, exact expiry at t + N, late events accepted only inside the window, no resurrection — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/sliding_window_counter.py
```
