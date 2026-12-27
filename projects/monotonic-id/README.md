# monotonic-id

A snowflake-style ID generator whose IDs strictly increase no matter what the clock does, where following a rolled-back clock down to a smaller ID — or wrapping the per-tick counter back to a repeat — is a contract violation, not a duplicate-key incident to find in production.

## The contract, in plain English

Clause by clause:

1. **Fixed node, fixed layout, starting empty:** an ID packs a 41-bit logical timestamp, a 10-bit node/worker id, and a 12-bit per-tick counter below a zero sign bit (`id = timestamp × 2²² + node × 2¹² + counter`), so IDs fit a signed 64-bit integer and sort by issue order. The node id is set at construction, must fit its field, and never changes; every operation carries that as a clause. A new generator has issued nothing: no last ID, no logical timestamp, issued count zero.
2. **Strictly increasing, therefore unique:** every returned ID is greater than every ID returned before it. The per-call clause is "greater than the last ID"; transitivity does the rest, and uniqueness is the corollary callers actually depend on. There is no call sequence — no clock behaviour at all — under which an ID repeats or goes backwards.
3. **Same tick counts, forward tick resets:** `next_id` reads the injected clock once. A reading ahead of the last logical timestamp starts that tick at counter 0. A reading on the same tick keeps the timestamp and increments the counter, so up to 4,096 IDs share one tick in the default layout, each greater than the last.
4. **Rollback is absorbed, never followed:** a reading behind the last logical timestamp — NTP correction, VM resume, manual clock change — keeps the logical timestamp and increments the counter exactly as a same-tick reading does. The clock catching back up to the logical timestamp continues the counter; passing it resets the counter. At no point does a smaller reading produce a smaller ID.
5. **Overflow borrows the next logical tick:** when the counter would overflow within one logical tick, the generator advances logically to timestamp + 1 at counter 0 rather than wrapping the counter, repeating an ID, or waiting for the wall clock. The cost is stated plainly: the decoded timestamp can run ahead of the wall clock under sustained overflow or a long rollback, and later readings on a borrowed tick continue its counter instead of restarting it.
6. **Node preserved, decode round-trips, accounts exact:** the node bits are preserved in every encoding, so generators with distinct node ids issue from disjoint ID spaces. `decode(encode(timestamp, counter))` returns exactly `(timestamp, node, counter)`, including at the field boundaries, and re-encoding a decoded ID reproduces it. `encode`, `decode`, `last_id`, and `issued_total` are pure — asking issues nothing — and the issued count grows by exactly one per `next_id` call. An out-of-range clock reading is rejected and changes nothing; exhausting the 41-bit timestamp field raises rather than wrapping.

Contracts talk about the generator through its *model* — the `(last_timestamp, counter, last_id, issued_total, last_clock_reading)` tuple — plus `next_timestamp`, `next_counter`, `next_model`, and `encode_value` in `specs/`, never about field layout. Reviewing `next_timestamp` and `next_counter` is reviewing the contract: if `next_timestamp` followed the raw clock reading, every ensures clause would prove a generator that goes backwards after a rollback; if `next_counter` wrapped modulo 4,096, every clause would prove a generator that repeats its first ID of the tick on the 4,097th call.

## What the proof must show

- The ordering lemma first: for a fixed node, `encode_value` is strictly increasing in the lexicographic order on `(timestamp, counter)`, because one timestamp step is 2²², more than the largest node-and-counter tail (1023 × 4096 + 4095 = 2²² − 1). Every monotonicity obligation is this lemma applied to a case split, plus the ghost invariant's encoding equation for the old last ID.
- The `next_id` case split is the reading against the last logical timestamp: nothing issued; reading ahead (fresh tick, counter 0, lexicographically greater whatever the old counter was); reading on or behind with counter room (the rollback arm — timestamp holds, counter steps, ID grows by exactly 1); reading on or behind with the counter full (the borrowed tick, `(last + 1, 0)` still greater than `(last, 4095)`). There is no follow-the-clock-down arm and no modulo arm in the specs for an implementation to match.
- The ghost invariant (`well_formed`: node and counter fit their fields, nothing-issued shape, last ID exactly the encoding of `(last_timestamp, node, counter)`, logical timestamp never behind the last clock reading) discharges the arithmetic: each call moves the model to `next_model`'s tuple, so the invariant is preserved rather than re-established.
- No-overflow rests on the requires clauses: the reading and the next logical timestamp must fit 41 bits and the issued count must have headroom, which is what keeps the packed ID below 2⁶³ with the sign bit zero. The contract states those bounds rather than assuming them away.
- There is no list induction anywhere in this project — no scans, no Vec. The obligations are one ordering lemma, one three-arm case split, and bounded arithmetic, and the proof file says so.

## Failure modes and limits

- **Borrowed time is visible:** under sustained overflow (more than 4,096 IDs per tick in the default layout) or a long rollback, the decoded timestamp runs ahead of the wall clock, and keeps running ahead until the clock catches up. A caller that decodes IDs to learn wall-clock time gets logical time instead. The alternative — waiting for the next real tick — blocks, and with an injected clock may wait forever; this contract chooses never to block and says so.
- **One generator per node id:** uniqueness across workers rests entirely on distinct node ids, assigned by the caller. Two generators sharing a node id are not coordinated and can collide; nothing here leases node ids or detects the clash.
- **Restart is not covered:** state is in memory. A restarted generator with the same node id whose clock has rolled back behind its pre-restart logical timestamp can reissue IDs. Persisting the last ID (or waiting out the rollback) across restarts is the caller's job; this contract is for one generator lifetime.
- **No thread safety:** `next_id` reads the clock and updates state as separate steps, so two threads sharing a generator without a lock can interleave. The contract is for one caller at a time, or a lock around each call.
- **Tick unit and epoch are the caller's:** the contract sees integer ticks. Milliseconds since a chosen epoch gives the 41-bit field about 69 years of range; a finer unit or an earlier epoch spends it faster, and the requires clauses stop admitting readings at the boundary rather than wrapping.
- **IDs leak structure:** timestamp, node, and per-tick count are readable by anyone holding an ID, and IDs are predictable. This is an ordering and uniqueness contract, not an unguessability one; do not use these IDs as secrets or capability tokens.

## Layout

- `monotonic_id.rattle` — `MonotonicIdGenerator`, `new`, `next_id`, `encode`, `decode`, `last_id`, `issued_total`, `node_id`, with contracts. Fixed node id, last logical timestamp and clock reading, counter, last ID, issued count.
- `specs/Lib.antt` — `node_id`, `last_timestamp`, `counter`, `last_id`, `issued_total`, `last_clock_reading`, `model`, `encode_value`, `decode_value`, `next_timestamp`, `next_counter`, `next_id_value`, `next_model`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the ordering lemma and the rollback and borrowed-tick arms.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/monotonic_id.py` implements this generator under contractcheck (7 contract clauses registered, 8 of 8 contract examples passing), checked against an independent oracle (plain dict arithmetic, the ID packed by multiplication rather than the demo's shifts, no shared code) over a seeded property test — 100 trials × 120 generations (12,000 IDs) with the injected clock held still, stepped forward a little or a lot, rolled back, and reset towards zero, at counter widths of 2–4 bits so overflow is reachable; the run exercised 810 readings ahead of the logical timestamp, 430 on it, and 10,760 behind it (rollback and borrowed ticks together), with 1,351 counter overflows borrowing the next logical tick, strict monotonicity and uniqueness asserted directly on every ID and not only through the oracle — with two deliberately broken variants, a raw timestamp-plus-counter generator that follows the clock down after a rollback and a counter that wraps modulo its capacity instead of borrowing, shown being caught by the `next_id` clause. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`monotonic_id.rattle`) | Python (`../../demos/monotonic_id.py`) |
| --- | --- |
| `specs.model` — (last_timestamp, counter, last_id, issued, last_clock_reading) | `_model(generator)` — the same tuple, same order |
| `specs.next_timestamp` / `specs.next_counter` — fresh tick ahead, hold-and-increment on or behind, borrow on overflow | `_next_transition(...)` inside the `_next_ok(...)` ensures clause for `next_id` |
| `specs.encode_value` / `specs.decode_value` — pack and unpack by multiplication and division | `_encode(...)` / `_decode(...)` behind the `encode`/`decode` clauses, by shifts and masks |
| `specs.well_formed` — fields fit, last ID is the encoding, logical timestamp never behind the reading | `_well_formed(...)` checked in the `next_id` ensures clause |
| Clock reading is an argument, bounded by requires clauses; fixed 41/10/12 layout | Clock is an injected callable read once per call, out-of-range readings and timestamp exhaustion raise and change nothing; narrower node/counter widths allowed so tests reach overflow in a handful of IDs, defaults exactly 41/10/12 |

The last row is the honest difference: the Rattle program takes the reading as an argument and states its bounds as requires clauses, while the Python demo injects the clock and raises. The contract shape — strictly increasing IDs, rollback absorbed by the counter, overflow borrowing the next logical tick, node preserved, decode round-tripping — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/monotonic_id.py
```
