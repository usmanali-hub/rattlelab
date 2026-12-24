# circuit-breaker

A circuit breaker (closed / open / half-open), where admitting a call the contract says to reject — during the cooldown, or past the half-open trial limit — is a contract violation, not a resilience bug to find during an outage.

## The contract, in plain English

Clause by clause:

1. **Three states, only these transitions:** closed → open when the threshold-th consecutive regular failure is recorded; open → half-open at the first acquire once the cooldown has elapsed; half-open → closed on a trial success; half-open → open on a trial failure. Nothing else moves the state — in particular open never goes straight to closed, closed never goes straight to half-open, and advancing the clock never half-opens anything by itself. Every mutating operation carries this as a clause (`allowed_transition` in `specs/`), not as a hope.
2. **Closed admits regular calls, and counts consecutive failures:** a regular success resets the count to 0, a regular failure adds one, and the failure that reaches `failure_threshold` opens the circuit at the current logical time. The count never jumps past the threshold: closed means strictly below it, so the threshold-th failure lands on it exactly.
3. **Open rejects fast until the cooldown has elapsed:** every acquire while `now < opened_at + cooldown` is rejected and changes nothing at all — no count moves, no state moves. The acquire at `opened_at + cooldown` exactly is admitted as the first trial of a half-open episode; one tick earlier is still rejected. A new episode also waits until no trial from the previous episode is still outstanding, so a trial outcome in half-open always belongs to the current episode.
4. **Half-open admits at most `trial_limit` trial calls:** once the episode's trial budget is spent, further acquires are rejected and change nothing, however long the outstanding trials take. A trial success closes the circuit and resets the failure count; a trial failure re-opens it with a fresh cooldown counted from the failure, not from the original opening, and the next episode gets a fresh trial budget.
5. **Outcomes are recorded under the kind admitted, counts never negative:** `try_acquire` returns `"regular"`, `"trial"`, or rejected; only a kind with a call outstanding can be recorded, so in-flight counts never go below zero and recording the same call twice is rejected. A straggler — a call admitted in an earlier state completing after the state moved on — leaves flight and moves nothing: a regular success does not close an open circuit, a regular failure does not restart the cooldown, a trial outcome outside half-open decides nothing.
6. **Counts are bounded, time only moves forward:** failures never exceed the threshold, trials used never exceed the trial limit, and each state carries exactly the counts it means (closed: below threshold, no episode, no `opened_at`; open: at threshold, episode over, `opened_at` set; half-open: at threshold, 1 to `trial_limit` trials used, cooldown elapsed). Time is an integer logical clock starting at 0; `advance(delta)` moves it forward by exactly `delta` and changes nothing else.

Contracts talk about the breaker through its *model* — the `(state, failures, trials_used, regular_in_flight, trial_in_flight, opened_at, now)` tuple — plus `acquire_result`, `acquire_model`, and `record_model` in `specs/`, never about field layout. Reviewing `acquire_model` and `record_model` is reviewing the contract: if `acquire_model` admitted a trial before `opened_at + cooldown`, every ensures clause would prove a breaker that gives a recovering dependency no quiet period; if it admitted trials past `trial_limit`, every clause would prove a half-open state that lets the full traffic through.

## What the proof must show

- The acquire case split is the core fact: closed admits regular, open rejects (model unchanged — that identity arm is what "rejects fast" means) until the cooldown has elapsed and no previous-episode trial is outstanding, half-open admits only while the trial budget lasts. The trial-outstanding condition on entering half-open is what makes the half-open invariant — every trial in flight belongs to the current episode — true by construction, so a trial outcome there can be trusted to decide the episode.
- The record case split is (kind, state, outcome), and only four of its twelve combinations move anything beyond the in-flight decrement: trial success closes, trial failure re-opens with `opened_at` assigned the current tick (the fresh cooldown), regular success resets the count, regular failure increments it and opens exactly at the threshold. The other eight are stragglers, and their arms never touch state or `opened_at` — that is why a late regular failure cannot restart a cooldown.
- The ghost invariant (`well_formed`: parameters positive, failures within the threshold, trials used within the limit, each state carrying its counts) discharges the arithmetic: the failure count grows from strictly below the threshold, so it lands on it rather than jumping past; `opened_at` is present exactly where the cooldown arithmetic needs it; trials used and trials in flight grow together, so the budget bound is the branch condition. The requires clauses discharge the decrements — only a kind with a call outstanding can be recorded — which is the counts-never-negative clause.
- No-overflow rests on the requires clause: times are u64, so `advance` requires `now + delta` to stay inside the clock. That bound is what makes cooldown arithmetic exact instead of wrapping; the contract states it rather than assuming it away.
- There is no list induction anywhere in this project — no scans, no Vec — which is what makes it a state-machine exercise rather than a data-structure one. The obligations are case splits and arithmetic, and the proof file says so.

## Failure modes and limits

- **Logical clock, not wall time:** nothing here reads a real clock. If the caller never calls `advance`, an open circuit never half-opens; if the caller advances in seconds while the cooldown was meant as minutes, trials start early. The contract guarantees behaviour per tick, not that ticks mean what the caller thinks.
- **No thread safety:** acquire and record are separate calls, so two threads sharing a breaker without a lock can interleave an acquire with a record and admit past the trial limit between them. The contract is for one caller at a time, or a lock around the pair.
- **Consecutive failures only:** this is a count of consecutive regular failures, reset by any regular success — not a failure-rate window. A dependency failing every other call forever never opens this breaker. Rate-based opening needs a window in the model, which this exercise deliberately does not carry.
- **Outcomes are the caller's word:** the breaker trusts `record_success`/`record_failure` to be called once per admitted call, under the kind returned. The requires clause catches recording with nothing outstanding, but it cannot catch a caller who records a failure as a success, or never records at all — an unrecorded trial also blocks the next half-open episode, by design, until it is recorded.
- **One trial success closes:** a single trial success closes the circuit however many trials are still outstanding; their later outcomes are stragglers and decide nothing. Callers who want several successes before closing need a success threshold in the model, not a larger trial limit.

## Layout

- `circuit_breaker.rattle` — `State`, `CallKind`, `CircuitBreaker`, `new`, `try_acquire`, `record_success`, `record_failure`, `advance`, `state`, `now`, with contracts. State, parameters, counts, `opened_at`, and the logical clock; no derived field.
- `specs/Lib.antt` — `params`, `state`, `now`, `model`, `in_flight_for`, `cooldown_elapsed`, `acquire_result`, `acquire_model`, `record_model`, `advance_model`, `allowed_transition`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the acquire and record case splits and the straggler arms.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/circuit_breaker.py` implements this breaker under contractcheck, checked against an independent reference state machine (a plain dict, transitions keyed by state/kind/outcome, no shared code) over seeded random event sequences (10,000 sequences of 6–14 events each — acquires, recorded successes and failures, clock advances — at failure thresholds 1–3, cooldowns 1–5, trial limits 1–3), with every state change checked against the allowed-transition set and two deliberately broken variants — a half-open state admitting trials without limit, and an open state ignoring the cooldown — shown being caught by the acquire clause. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`circuit_breaker.rattle`) | Python (`../../demos/circuit_breaker.py`) |
| --- | --- |
| `specs.model` — (state, failures, trials used, in-flight counts, opened_at, now) | `_model(breaker)` — the same tuple, same order |
| `specs.acquire_result` / `specs.acquire_model` — admit or reject by state, cooldown, and trial budget; rejection is the identity | `_acquire_ok(...)` ensures clause, including rejected acquires changing nothing |
| `specs.record_model` — four (kind, state, outcome) arms move the breaker, eight straggler arms move nothing | `_success_ok(...)` / `_failure_ok(...)` ensures clauses over the same case split |
| `specs.in_flight_for` requires: only a kind with a call outstanding can be recorded | `_recordable(...)` requires clauses, including rejecting kinds that are neither `"regular"` nor `"trial"` |
| `specs.well_formed` — parameters positive, counts bounded, each state carrying its counts | `_well_formed(...)` checked in every ensures clause |
| `advance` ensures: clock forward by delta, model otherwise untouched | `_advance_ok(...)` ensures clause, cooldown taking effect at the next acquire included |
| u64 times — `advance` requires `now + delta` inside the clock | `@requires` clause rejects out-of-range deltas; Python times are unbounded, so no overflow clause is needed |

The last rows are the honest differences: the Rattle program's times are u64, so its `advance` carries a no-overflow requires clause the Python demo does not need, and its call kind is an enum, so the demo's requires clause also rejects kinds that are neither `"regular"` nor `"trial"`. The contract shape — threshold opens, open rejects until the cooldown, half-open trial limit, trial success closes, trial failure re-opens with a fresh cooldown, stragglers move nothing, counts never negative, logical time only forward — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/circuit_breaker.py
```
