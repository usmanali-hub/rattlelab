# rattlelab

Projects built with Rattle, Anthropic's proof-carrying language.

Rattle is a Rust-like language where functions carry `requires`/`ensures` contracts that are proved in the AnTT proof assistant, with proofs carried down to the executable's bytes. Anthropic released it as a research preview on 2026-12-17, built for a world where LLMs write most code. rattlelab is a working collection of small Rattle projects: each one states its contract in plain English, writes the program in Rattle's style, and lists exactly what its proof must show.

## Projects

| Project | Contract in one line |
| --- | --- |
| [bounded-queue](projects/bounded-queue/) | Push on a full queue fails and changes nothing; pop returns the oldest element; size never exceeds capacity; push-then-pop on an empty queue returns the pushed value; pop on empty fails and changes nothing. |
| [token-bucket](projects/token-bucket/) | Tokens never negative, never above capacity; refill adds rate × elapsed, capped; acquire succeeds iff enough tokens and deducts exactly n; a failed acquire changes nothing; time never goes backwards. 7 contract clauses, runtime-checked. |
| [saturating-counter](projects/saturating-counter/) | Value always within [0, MAX]; add(n) gives min(old + n, MAX); sub(n) gives max(old − n, 0); add(0)/sub(0) change nothing; add-then-sub returns the original value when nothing saturated; increment at MAX stays at MAX, never wraps. 7 contract clauses, runtime-checked. |
| [ring-log](projects/ring-log/) | Fixed capacity, length never above it; append returns a strictly increasing sequence number, never reused after wraparound; oldest retained sequence is max(0, next_seq − capacity); read(seq) returns the entry iff it has not been overwritten, None for overwritten and future sequences; entries in sequence order. 7 contract clauses, runtime-checked. |
| [ttl-cache](projects/ttl-cache/) | Fixed capacity, stored size never above it; entry live exactly while now < expiry on an integer logical clock; get returns the value iff live, expired never returned; overwrite refreshes expiry; put purges expired first, then evicts least-recently-used only if still full; time only moves forward. 7 contract clauses, runtime-checked. |
| [circuit-breaker](projects/circuit-breaker/) | Closed admits regular calls, threshold-th consecutive failure opens; open rejects fast, changing nothing, until the cooldown elapses; half-open admits at most the trial limit, trial success closes, trial failure re-opens with a fresh cooldown; straggler outcomes move nothing; counts never negative; only the specified transitions. 7 contract clauses, runtime-checked. |
| [semaphore](projects/semaphore/) | Permits never negative, never above capacity, available + held == capacity at all times; non-blocking acquire succeeds iff enough permits are available, multi-permit atomic, above capacity never; release succeeds iff that many permits are held, over-release rejected whole, never clamped; acquired == released + held + forgotten; reset restores full and returns the forgotten count. 7 contract clauses, runtime-checked. |
| [debouncer](projects/debouncer/) | Signal supersedes any pending value and restarts the quiet period, so continuous signals postpone emission indefinitely; advance emits the latest value exactly at the deadline tick, exactly once, never before; flush emits now, cancel drops, both no-ops when idle; a pending deadline always lies in (now, now + quiet]; signals == emitted + superseded + cancelled + pending. 7 contract clauses, runtime-checked. |
| [monotonic-id](projects/monotonic-id/) | Every ID greater than every ID before it, so IDs are unique; same tick increments the counter, a forward tick resets it; a rolled-back clock is absorbed by the counter and never yields a smaller ID; counter overflow borrows the next logical tick instead of wrapping; node bits preserved in every encoding; decode round-trips timestamp, node, and counter. 7 contract clauses, runtime-checked. |
| [lease-manager](projects/lease-manager/) | Acquire succeeds exactly when no live lease blocks the resource and returns a fresh fencing generation, never reused; a lease is live exactly while now < expiry on an integer logical clock, and expiry frees the resource for anyone; renew and release succeed only for the current holder with the current generation before expiry, so a stale holder cannot renew over or release a successor's lease; failed operations change nothing, generation counter included. 7 contract clauses, runtime-checked. |
| [backoff-scheduler](projects/backoff-scheduler/) | Nominal delay is min(cap, base × multiplier^attempt), non-decreasing and never above the cap even at attempt 10,000; schedule returns a delay in [0, cap] or None past the max attempts, changing nothing; full jitter in [0, nominal], equal jitter in [nominal // 2, nominal], exactly one draw per jittered schedule from the seeded generator; same seed and call sequence, same delays; reset restores counters and generator so the sequence repeats. 7 contract clauses, runtime-checked. |
| [hysteresis-switch](projects/hysteresis-switch/) | On threshold strictly above off threshold, equal or swapped rejected at construction; reaching the on threshold turns on and falling to the off threshold turns off, whatever the prior state; values strictly inside the band hold the prior state, so in-band oscillation never flaps; transitions only on outer crossings, counted exactly; output depends on history only through the state, and a monotone sweep across the band crosses exactly once each way; reset restores the defined initial state. 7 contract clauses, runtime-checked. |
| [sliding-window-counter](projects/sliding-window-counter/) | Exact count of events in the last N ticks on an injected clock, window (now - N, now] with the left edge excluded and the right edge included; recording at the current reading raises the count by exactly one; advancing time never increases the count; an event expires at exactly t + N; late events accepted only while still inside the window, expired and future stamps rejected whole; a backwards clock is rejected and resurrects nothing, reset is the one re-baseline. 7 contract clauses, runtime-checked. |
| [dedupe-window](projects/dedupe-window/) | Bounded-memory duplicate detector remembering the last N distinct IDs, FIFO; check_and_add returns True iff the ID is currently held, a just-added ID is a duplicate on immediate re-check, and a duplicate check does not refresh its position; a new ID at a full window evicts exactly the oldest, so after N newer distinct IDs an evicted ID may be accepted again; size is the distinct IDs held, never above capacity; accepted == size + evicted. 7 contract clauses, runtime-checked. |
| [g-counter](projects/g-counter/) | Grow-only CRDT counter: each replica increments only its own slot, increment by n adds exactly n locally and the value never decreases; value is the sum of the per-replica counts; merge is per-replica maximum over the union, so it is idempotent, commutative, and associative, and merging a stale copy never loses increments; fork bootstraps a new replica at the same value, replica IDs must be unique. 7 contract clauses, runtime-checked. |

bounded-queue, token-bucket, and saturating-counter were the three documented projects rattlelab needed before publishing; that milestone is reached, and ring-log, ttl-cache, circuit-breaker, semaphore, debouncer, monotonic-id, lease-manager, backoff-scheduler, hysteresis-switch, sliding-window-counter, dedupe-window, and g-counter are the fourth, fifth, sixth, seventh, eighth, ninth, tenth, eleventh, twelfth, thirteenth, fourteenth, and fifteenth documented projects since. Each project's contract is runtime-checked today.

Each project carries its Rattle source with `specs/` and `proofs/` alongside it, and its README states the contract in plain English, what the proof must show, and its honest status.

## How Rattle contracts work, in five lines

1. `requires { P }` states what the caller must prove before the call; `ensures { Q }` states what the function guarantees when it returns.
2. Clauses are written in AnTT, the proof language, over mathematical values — a vector is a list, a queue is its FIFO model — with vocabulary defined in `specs/`.
3. The compiler turns each function into proof obligations; a proof is a value filling in those goals, checked by AnTT at build time.
4. `#[total]` adds no-panic and termination; operators create obligations instead of runtime checks (addition must not overflow, indexing must be in range).
5. The checker guarantees the code meets the contract as written — reviewing that the contract says what you meant stays on the human.

## Status, stated plainly

Nothing in this repo is machine-checked yet. The Rattle projects are written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md); building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this repo was written on. Machine-checking is pending hardware, and every project README says so. No proof here is claimed checked when it was not.

## Runtime checking today: contractcheck

`contractcheck/` is a small Python checker in Rattle's contract style — `@requires` and `@ensures` decorators with `old()` value capture, plus a CLI that runs a module's `example_*` contract examples and reports them like a proof-obligation list. Runtime checking covers the executions tried; it is not proof. It exists so the contracts in this repo are enforced on real runs while the proof hardware is pending.

```bash
python -m contractcheck check demos/bounded_queue.py
python -m contractcheck check demos/token_bucket.py
python -m contractcheck check demos/saturating_counter.py
python -m contractcheck check demos/ring_log.py
python -m contractcheck check demos/ttl_cache.py
python -m contractcheck check demos/circuit_breaker.py
python -m contractcheck check demos/semaphore.py
python -m contractcheck check demos/debouncer.py
python -m contractcheck check demos/monotonic_id.py
python -m contractcheck check demos/lease_manager.py
python -m contractcheck check demos/backoff_scheduler.py
python -m contractcheck check demos/hysteresis_switch.py
python -m contractcheck check demos/sliding_window_counter.py
python -m contractcheck check demos/dedupe_window.py
python -m contractcheck check demos/g_counter.py
```

Real output:

```
contractcheck check: demos/bounded_queue.py

Contracts registered (4):
  BoundedQueue.peek: ensures lambda self, result, old: result == (_model(old.self)[0] if _model(old.self) else None)
  BoundedQueue.pop: ensures lambda self, result, old: _pop_ok(self, result, old)
  BoundedQueue.push: ensures lambda self, value, result, old: _push_ok(self, value, result, old)
  BoundedQueue.push: requires lambda self, value: 0 <= value <= U64_MAX

Contract examples (7):
  PASS  example_capacity_one_edge
  PASS  example_fifo_order
  PASS  example_peek_does_not_consume
  PASS  example_pop_on_empty_fails_and_changes_nothing
  PASS  example_push_on_full_fails_and_changes_nothing
  PASS  example_push_pop_roundtrip_on_empty
  PASS  example_wraparound_cycles_match_deque_oracle

Verdict: PASS — 7 of 7 examples passed
Note: runtime checking covers the executions tried, not all inputs. This is not a proof.
```

The wraparound example runs 2,000 interleaved push/pop operations on a capacity-4 ring buffer against a `collections.deque` oracle; the test suite stresses 5,000 operations at capacity 5 and shows a deliberately LIFO `pop` being caught by the FIFO clause.

The token-bucket demo registers 7 contract clauses and passes 7 of 7 contract examples the same way. Its test suite runs a seeded property test — 30 trials × 200 random operations (clock advances, acquires, refills) against an independent reference model, exact `Fraction` arithmetic throughout — and shows a deliberately partial-deducting `try_acquire` being caught by the failure-atomicity clause.

The saturating-counter demo registers 7 contract clauses and passes 8 of 8 contract examples: clamping at both bounds, no wrap on an overflowing add, the add-then-sub round-trip under its no-saturation precondition (with the saturating counterexample shown honestly), zero operations as no-ops, and large adds landing exactly on MAX. Its test suite runs the same seeded property shape — 30 trials × 200 random operations (adds, subs, increments, decrements) against an independent reference model — and shows a deliberately wrapping (modulo) `add` being caught by the clamp clause.

The ring-log demo registers 7 contract clauses and passes 8 of 8 contract examples: sequence numbers strictly increasing through wraparound, overwritten entries reading as None rather than as the newer entry that reused the slot, boundary reads at the oldest and newest retained sequences, and entries in sequence order after multiple wraparounds. Its test suite runs a seeded property test — 30 trials × 300 random operations (appends, reads from long-overwritten to future sequences, entry listings) at capacities 1–8 against an independent list-based oracle, plus a 5,000-append run at capacity 4 — and shows a deliberately stale-reading `read` (straight to the slot, no retained-range check) being caught by the read clause.

The ttl-cache demo registers 7 contract clauses and passes 8 of 8 contract examples: an entry answering one tick before expiry and missing at the expiry tick, overwrite refreshing expiry from the overwrite time, expired entries purged before any live least-recently-used entry is evicted, and a get hit refreshing recency without extending life. Its test suite runs a seeded property test — 40 trials × 250 random operations (10,000 operations: puts, gets, clock advances including jumps that expire everything) at capacities 1–5 against an independent dict-based oracle — and shows two deliberately broken variants, a `get` with no expiry check and a `put` evicting the most-recently-used entry, being caught by the get and put clauses.

The circuit-breaker demo registers 7 contract clauses and passes 8 of 8 contract examples: the threshold-th consecutive failure opening the circuit (and a success resetting the run), open rejecting fast with the model unchanged until the cooldown tick itself admits the first trial, the half-open trial limit rejecting a third trial while two are outstanding, a trial failure re-opening with a fresh cooldown counted from the failure, and straggler outcomes moving nothing. Its test suite runs a seeded property test — 10,000 random event sequences of 6–14 events each (acquires, recorded successes and failures, clock advances) at failure thresholds 1–3, cooldowns 1–5, and trial limits 1–3 against an independent reference state machine, every state change checked against the allowed-transition set — and shows two deliberately broken variants, a half-open state admitting trials without limit and an open state ignoring the cooldown, being caught by the acquire clause.

The semaphore demo registers 7 contract clauses and passes 8 of 8 contract examples: acquiring to empty and failing at zero with nothing changed, an over-release rejected whole rather than clamped (including releasing into a full semaphore without inflating permits above capacity), multi-permit acquire atomic with above-capacity asks never succeeding, and reset forgetting held permits while the accounts still balance. Its test suite runs a seeded property test — 200 trials × 100 random operations (20,000 operations: single and multi-permit acquires and releases with counts running past capacity, and resets) at capacities 1–6 against an independent dict-based oracle, the invariant and accounting identity asserted after every operation — and shows two deliberately broken variants, an over-release inflating permits above capacity and an acquire at zero going negative, being caught by the release and acquire clauses.

The debouncer demo registers 7 contract clauses and passes 8 of 8 contract examples: emission at the deadline tick and not one tick before, a signal inside the quiet period superseding the pending value and restarting the deadline so nothing emits at the old one, continuous signals postponing emission until a full quiet period of silence, and flush and cancel as no-ops when idle. Its test suite runs a seeded property test — 200 trials × 100 random operations (20,000 operations: signals with repeating values, clock advances straddling the deadline, flushes, cancels, and pending queries) at quiet periods 1–5 against an independent dict-based oracle, the deadline window and accounting identity asserted after every operation — and shows two deliberately broken variants, a signal that replaces the value but keeps the original deadline and an advance that emits whenever the clock moves, being caught by the signal and advance clauses.

The monotonic-id demo registers 7 contract clauses and passes 8 of 8 contract examples: same-tick counter increments, a forward tick resetting the counter, a 900-tick clock rollback absorbed by the counter with no smaller or repeated ID, counter overflow borrowing the next logical tick (at 2 counter bits, so the fifth ID in one tick lands on the next), node bits preserved with distinct nodes issuing from disjoint spaces, and decode round-tripping at the field boundaries. Its test suite runs a seeded property test — 100 trials × 120 generations (12,000 IDs) with the injected clock held still, stepped forward, rolled back, and reset towards zero at counter widths of 2–4 bits against an independent dict-based oracle, strict monotonicity and uniqueness asserted on every ID — exercising 810 readings ahead of the logical timestamp, 430 on it, and 10,760 behind it, with 1,351 counter overflows borrowing the next logical tick, and shows two deliberately broken variants, a raw timestamp-plus-counter generator that follows the clock down after a rollback and a counter that wraps modulo its capacity, being caught by the next_id clause.

The lease-manager demo registers 7 contract clauses and passes 8 of 8 contract examples: acquire exclusive until release with failed acquires consuming no generation, expiry freeing the resource at the expiry tick itself, renew before expiry restating the expiry and renew after expiry refused as no resurrection, and a stale holder unable to release or renew a successor's lease even with the successor's holder id and the stale generation. Its test suite runs a seeded property test — 50 trials × 250 random operations (12,500 operations: acquires, renews, releases, clock advances, holder queries) over 4 resources and 4 holders against an independent dict-based oracle, exclusivity and generation distinctness asserted after every operation — exercising 2,040 successful acquires, 2,294 blocked acquires, 633 renews, 1,907 failed renews, 518 releases, 1,403 failed releases, and 1,865 advances, 882 of them crossing at least one expiry, and shows two deliberately broken variants, a renew with no expiry check and a release with no holder or generation check, being caught by the renew and release clauses.

The backoff-scheduler demo registers 7 contract clauses and passes 8 of 8 contract examples: the no-jitter sequence growing to the cap and staying there, full jitter inside [0, nominal] and equal jitter at or above half the nominal, exhaustion returning None with counters and generator state unchanged, the same seed reproducing the same sequence and reset repeating it, and attempt 10,000 landing on the cap without forming the power. Its test suite runs a seeded property test — 50 trials × 250 random operations (12,500 operations: schedules with attempts running past the max, nominal queries, resets, state queries) across per-trial configurations against an independent oracle (plain arithmetic plus its own `random.Random`), the delay bounds and jitter ranges asserted after every landed schedule — exercising 4,105 successful schedules, 2,779 exhausted refusals, 1,612 schedules at the cap, 2,735 jittered draws, and 1,256 resets, and shows four deliberately broken variants, an uncapped nominal, jitter drawn above the cap, a generator reseeded before every draw, and a reset that does not restore the generator, being caught by the schedule and reset clauses.

The hysteresis-switch demo registers 7 contract clauses and passes 8 of 8 contract examples: the defined initial state answering an in-band first sample, boundary values crossing in both directions, a signal oscillating inside the band causing zero transitions where a single threshold at the midpoint flips 99 times in 100 samples, repeated values never re-transitioning, and monotone sweeps crossing exactly once each way. Its test suite runs a seeded property test — 12,500 random input sequences of 6–14 samples each (124,988 samples) across per-sequence configurations (off threshold, band width with width 1 included, initial state) against an independent dict-based oracle, output and model asserted after every sample and every in-band sample asserted to hold the prior state — exercising 37,745 transitions (18,842 on, 18,903 off), 49,833 in-band samples with zero transitions among them, and 75,155 outer samples — and shows two deliberately broken variants, a single-threshold switch deciding at the band's midpoint and a switch consulting the thresholds swapped, being caught by the update clause.

The sliding-window-counter demo registers 7 contract clauses and passes 8 of 8 contract examples: the left edge excluded and the right edge included at the same reading, recording raising the count by exactly one (including after a clock jump, measured at the new reading), an event counting one tick before expiry and gone at exactly t + N, a late event accepted inside the window and expiring on its own timestamp, and a backwards clock rejected with nothing resurrected until reset re-baselines. Its test suite runs a seeded property test — 50 trials × 250 random operations (12,500 operations: records, late and future stamps straddling both edges, clock advances, backwards-clock attempts, pure queries, resets) at windows 1–20 against an independent naive oracle (every accepted timestamp ever, counted by scanning for the window), model asserted after every operation — exercising 4,236 records, 1,830 accepted late events, 796 too-late and 607 future rejections, 3,069 advances dropping 3,529 events by expiry, 681 backwards-clock rejections, and 630 resets — and shows three deliberately broken variants, a counter keeping the excluded left edge, a counter that never expires, and a counter accepting already-expired late events, being caught by the count and record_at clauses.

The dedupe-window demo registers 7 contract clauses and passes 8 of 8 contract examples: a just-added ID reported duplicate on immediate re-check, size never above capacity with FIFO eviction oldest first, the eviction boundary exact (still held after N − 1 newer distinct IDs, evicted by the Nth and then accepted again), a duplicate check not refreshing position so a hot duplicate still ages out, and contains recording and refreshing nothing. Its test suite runs a seeded property test — 50 trials × 250 random operations (12,500 operations: check_and_add, contains, pure queries, invalid IDs, resets) at capacities 1–8 against an independent naive oracle (held IDs in a plain list, membership by scan, eviction by popping the front), model asserted after every operation — exercising 5,961 accepted IDs, 2,178 duplicates, 3,941 evictions, 2,262 IDs re-accepted after eviction, 518 contains hits and 1,403 misses, 590 invalid-ID rejections, and 607 resets — and shows three deliberately broken variants, an unbounded set that never evicts, a detector evicting the newest ID instead of the oldest, and a detector refreshing position on a duplicate, being caught by the check_and_add clause.

The g-counter demo registers 7 contract clauses and passes 8 of 8 contract examples: increment by n adding exactly n to the own slot only, merge taking the per-replica maximum so neither side's increments are lost or doubled, duplicate delivery and self-merge changing nothing, opposite delivery orders and both groupings of three replicas landing on the same counts, and a stale copy redelivered after both sides moved on dropping nothing back down. Its test suite runs a seeded property test — 50 trials × 250 random operations (12,500 operations: increments, merges between live replicas, merges of stale copies captured earlier, pure queries, invalid inputs, and forks adding new replicas) starting from 3–5 replicas and growing to at most 8, against an independent dict-based oracle, model and value monotonicity asserted after every operation and every trial ending in a full sync converging on the per-replica maxima — exercising 5,609 increments totalling 14,031, 3,693 live merges (2,899 changing the state, 794 changing nothing), 1,152 stale-copy merges (813 changing nothing), 1,116 pure queries, 739 invalid-input rejections, and 191 forks, all 50 trials converging — and shows three deliberately broken variants, a merge that sums the two sides and double-counts shared history, a last-writer-wins merge overwriting slots, and an increment raising every known slot, being caught by the merge and increment clauses. Tests: `pytest` — 296 passed.

## Quickstart

```bash
python -m pytest                                          # contractcheck + demo tests
python -m contractcheck check demos/bounded_queue.py      # runtime-check the queue contract
python -m contractcheck check demos/token_bucket.py       # runtime-check the limiter contract
python -m contractcheck check demos/saturating_counter.py # runtime-check the counter contract
python -m contractcheck check demos/ring_log.py           # runtime-check the ring log contract
python -m contractcheck check demos/ttl_cache.py          # runtime-check the ttl cache contract
python -m contractcheck check demos/circuit_breaker.py    # runtime-check the circuit breaker contract
python -m contractcheck check demos/semaphore.py          # runtime-check the semaphore contract
python -m contractcheck check demos/debouncer.py          # runtime-check the debouncer contract
python -m contractcheck check demos/monotonic_id.py       # runtime-check the monotonic id contract
python -m contractcheck check demos/lease_manager.py       # runtime-check the lease manager contract
python -m contractcheck check demos/backoff_scheduler.py   # runtime-check the backoff scheduler contract
python -m contractcheck check demos/hysteresis_switch.py    # runtime-check the hysteresis switch contract
python -m contractcheck check demos/sliding_window_counter.py # runtime-check the sliding window counter contract
python -m contractcheck check demos/dedupe_window.py         # runtime-check the dedupe window contract
python -m contractcheck check demos/g_counter.py             # runtime-check the g-counter contract
```

Python 3.11+, standard library only; pytest is the sole dev dependency. The Rattle projects need the Rattle toolchain (32 GiB RAM to build from source).

## Reading guide

- `projects/` — the Rattle projects, each with its own README stating its contract and honest status.
- `contractcheck/` — runtime contract checking in Rattle's style.
- `demos/` — each project's contract running today under contractcheck.

## Roadmap

1. Build Rattle when hardware allows (32 GiB RAM); machine-check every project and publish the verdicts, including the axioms each proof uses.
2. More projects in the same style. The token bucket rate limiter, the saturating counter, and the ring log (oldest entries overwritten in order, reads never torn) from this list are done: [token-bucket](projects/token-bucket/), [saturating-counter](projects/saturating-counter/), and [ring-log](projects/ring-log/).
3. Contract exercises: small functions with one contract each, as a worked path from `requires`/`ensures` basics to frame properties.

The flagship verified-code projects live in [verity](https://github.com/usmanali-hub/verity); rattlelab is the wider Rattle projects collection.
