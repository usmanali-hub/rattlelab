# g-counter

A grow-only CRDT counter (a G-Counter) for replicas that count without coordinating — each replica increments only its own slot, and merging takes the per-replica maximum, so state can be exchanged in any order, any number of times, over an unreliable channel, and every replica that has seen the same states agrees on the same value with no increment lost and none counted twice.

## The contract, in plain English

Clause by clause:

1. **Shape and identity:** a counter belongs to one replica, named by a u64 replica ID fixed at construction. Its state is a map from replica ID to that replica's count, its own ID always present (starting at 0), every count in [0, 2^64 − 1]. `snapshot()` is the map as `(replica, count)` pairs sorted by replica, known zero slots included. Replica IDs must be unique across live replicas — that assignment is the caller's deployment obligation, stated here because the contract cannot enforce it (see Failure modes).
2. **Increment is exact and local:** `increment(n)`, for a non-negative integer n (default 1), adds exactly n to this replica's own slot and to no other slot, and returns the new value, which is therefore exactly n more than before. The value never decreases under increment, and `increment(0)` changes nothing. There is deliberately no decrement and no reset: grow-only is the contract, not a missing feature.
3. **Value is the sum:** `value()` is exactly the sum of the per-replica counts in `snapshot()`, and `count(r)` is r's stored count, or 0 for a replica never seen. `value()`, `count()`, `snapshot()`, and `replica_id()` are pure queries; asking changes nothing.
4. **Merge is per-replica maximum:** `merge(other)` sets each replica's count to the maximum of the two counters' counts for that replica, over the union of the replicas either side knows, and returns the new value. No count ever decreases under merge, so the value after a merge is at least each side's value before it, and it equals the sum of the per-replica maxima. The other counter is unchanged; merging is learning, not becoming, and it is one-directional until the other side merges back.
5. **Merge algebra:** merge is idempotent (merging the same state again, or merging itself, changes nothing), commutative, and associative, because per-replica maximum is. Delivery order and duplicate delivery therefore do not matter: replicas that have merged the same set of states hold the same counts and the same value, whatever order they merged in. This is the convergence clause, and it is a property of `merged_counts` in `specs/`, exercised directly in the tests rather than stated as a single call's ensures.
6. **A stale merge loses nothing:** merging an older copy of a counter — one whose counts are component-wise at or below the current counts — changes nothing. Increments learned since the stale copy was taken survive it, however often the stale copy is redelivered, and merging a newer state and then a stale one leaves the newer state in place.
7. **Fork and invalid input:** `fork(new_replica_id)`, for an ID not already known to this counter, returns a new counter for that replica carrying a copy of these counts plus its own zero slot, at the same value; this counter is unchanged, and the fork then increments only its own slot. Construction rejects a replica ID that is not an integer in [0, 2^64 − 1]; `increment` rejects a negative or non-integer amount and an amount that would push the own slot past 2^64 − 1; `count` and `fork` reject an invalid ID, `fork` also an already-known one; `merge` rejects anything that is not a well-formed GCounter. Every rejection raises and changes nothing.

Contracts talk about the counter through its *model* — the `(own replica, sorted (replica, count) pairs)` — plus `lookup`, `insert_max`, `merged_counts`, `raised_counts`, and `insert_zero` in `specs/`, never about field layout. Reviewing those definitions is reviewing the contract: if `merged_counts` summed the two sides instead of taking the per-replica maximum, every ensures clause would prove a counter that double-counts shared history on every re-merge; if it took the other side's counts wholesale, the clauses would prove a last-writer-wins counter that loses increments to any stale copy.

## What the proof must show

- The merge equation slot by slot: for every replica, its count in `merged_counts left right` is the larger of its counts in `left` and `right` (`lookup_merged`, induction through `lookup_insert_max`). No count decreases, the value is the sum of the per-replica maxima, and each side's value is at most the merged value.
- The algebra from that equation: idempotence, commutativity, and associativity of `merged_counts` on sorted lists, by extensionality — two sorted lists with the same lookup at every replica and the same known set are the same list — because maximum is idempotent, commutative, and associative on each slot. Convergence is this lemma read across replicas.
- The stale clause: if every count in the stale list is at or below the matching count in the current list, merging the stale list returns the current list unchanged, by the merge equation and extensionality.
- Increment exactness: raising a present replica's slot by n raises its lookup and the value by exactly n and leaves every other lookup unchanged (`lookup_raised`, induction); presence of the own slot is the `well_formed` invariant, without which increment could raise nothing and still satisfy its model equation.
- Fork and the queries: inserting a zero slot for an unknown replica keeps the list sorted, leaves every carried count and the value unchanged, and makes the new replica known at 0; the count scan is `lookup` with absent read as 0. No-overflow rests on the requires clauses: increment, merge, and value require the returned sum to fit u64, and every scan stops at the Vec's length.

## Failure modes and limits

- **Grow-only means grow-only:** there is no decrement, no reset, and no way to correct an over-count. A workload that needs to go down needs a different structure (a PN-Counter, two G-Counters with the value as their difference, with its own contract); bolting a decrement onto this one breaks clause 6, because a decremented slot merged against a stale copy climbs back up.
- **Replica IDs must be unique, and only the caller can ensure it:** two live replicas sharing one ID increment the same slot, and maximum-merge keeps only the larger count, silently losing the rest. `fork` refuses an ID already known to the counter it forks from, but uniqueness against replicas that counter has never seen — two forks of the same parent given the same new ID, say — is a deployment obligation. IDs are u64 integers; a caller with named replicas numbers them first, and that mapping is the caller's.
- **State grows with the number of replicas ever known:** one slot per replica, kept forever, zero slots included; there is no pruning, compaction, or replica retirement, because dropping a slot is exactly how a stale merge would resurrect or lose counts. A system with unbounded replica churn pays unbounded state, or needs a membership protocol this project does not have.
- **Restart is not covered:** state is in memory. A replica that restarts under the same ID from zero and increments before re-merging its old state can lose those increments to the maximum when the old state arrives, if its new count is still below the old one. Persist the snapshot, or restart under a fresh ID forked from a peer; the contract covers neither choice.
- **No transport:** `snapshot()` is the state, but there is no wire format, versioning, delta state, or anti-entropy protocol. Sending the whole snapshot every time is correct under clause 5 and wasteful in proportion to the replica count; delta shipping is the caller's engineering on top.
- **One writer per replica:** increment is read-modify-write on the own slot, so two threads incrementing one counter without a lock can lose an increment locally, before merge ever sees it. The contract is for one caller at a time per counter, or a lock around each call; distinct replicas need no coordination at all, which is the point.
- **Bounds:** each slot stops at 2^64 − 1 and an increment past it is rejected whole rather than wrapping. The value is the sum of the slots, so it can exceed u64 across many replicas; the Python demo returns it exactly, while the Rattle program's u64 return carries a requires clause that the sum fits.

## Layout

- `g_counter.rattle` — `GCounter`, `ReplicaCount`, `new`, `increment`, `merge`, `value`, `count`, `snapshot`, `fork`, `replica_id`, with contracts, plus the `total`, `raised`, `merged_with` (two-pointer maximum walk), and `with_zero` helpers. Own replica ID and counts sorted by replica.
- `specs/Lib.antt` — `replica`, `counts`, `model`, `lookup`, `count_of`, `known`, `value_of`, `value`, `larger`, `insert_max`, `merged_counts`, `raised_counts`, `insert_zero`, `after_increment`, `after_merge`, `after_fork`, `sorted`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the merge-equation, algebra, stale-merge, and increment inductions.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/g_counter.py` implements this counter under contractcheck (7 contract clauses registered, 8 of 8 contract examples passing), checked against an independent oracle (one plain dict per replica, increment by adding to the own key, merge by per-key maximum written out as a loop — the naive definition, no shared code) over a seeded property test — 50 trials × 250 random operations (12,500 operations: increments, merges between live replicas, merges of stale copies captured earlier, pure queries, invalid inputs, and forks adding new replicas, starting from 3–5 replicas and growing to at most 8) with the model asserted after every operation and each trial ending in a full sync where every replica must converge on the per-replica maxima — exercising 5,609 increments totalling 14,031 (938 of them by zero), 3,693 live merges (2,899 changing the state, 794 changing nothing), 1,152 stale-copy merges (813 of them changing nothing), 1,116 pure queries, 739 invalid-input rejections with the model unchanged, and 191 forks, with all 50 trials converging — with three deliberately broken variants, a merge that sums the two sides and double-counts shared history, a last-writer-wins merge that overwrites slots and loses increments to a stale state, and an increment that raises every known slot instead of only its own, shown being caught by the merge and increment clauses. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`g_counter.rattle`) | Python (`../../demos/g_counter.py`) |
| --- | --- |
| `specs.model` — (own replica, sorted counts) | `_model(counter)` — the same pair, sorted (replica, count) tuples |
| `specs.merged_counts` — per-replica maximum over the union, through `insert_max` | `_merged_pairs` — the same maximum over the union; the merge clause compares result, every slot, and the other counter against it on every call |
| IDs and counts are `u64` by type; fork onto a known ID is a requires clause | IDs outside [0, 2^64 − 1], negative amounts, own-slot overflow, and fork onto a known ID raise `ValueError` and change nothing |
| `value`/`increment`/`merge` return `u64`, with a requires clause that the sum fits | Python integers are unbounded, so the demo returns the exact sum with no bound |

The integer row is the honest difference in range: Python integers are unbounded, so the demo checks the u64 ID and slot ranges explicitly while its value needs no bound, and the Rattle program carries the ranges in the type plus a sum-fits requires clause. The contract shape — own-slot increment, per-replica-maximum merge, value as the sum, stale merges powerless — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/g_counter.py
```
