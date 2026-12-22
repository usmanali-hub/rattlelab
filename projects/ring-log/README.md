# ring-log

An append-only ring log with sequence numbers, where overwriting the oldest entry is a contract, not a surprise.

## The contract, in plain English

Clause by clause:

1. **Capacity is fixed, length is bounded:** the log holds at most `capacity` entries, the capacity never changes after construction, and the length never exceeds it. Length is exactly `min(next_seq, capacity)` — it grows by one per append until the log first fills, then stays at `capacity`.
2. **Sequence numbers strictly increase and are never reused:** the first append returns `0`, each later append returns exactly one more than the previous append returned. Wraparound does not reuse numbers: when an entry lands in a slot an older entry used, it carries its own new sequence, and the older sequence is gone for good.
3. **The oldest retained sequence is `max(0, next_seq - capacity)`:** before the log first fills, the oldest retained entry is sequence `0`; after that, every append advances the oldest retained sequence by one. There is no other state to consult — the retained window is `[oldest, next_seq)`, determined by the append count and the capacity alone.
4. **`read(seq)` returns the entry if and only if it has not been overwritten:** exactly when `oldest ≤ seq < next_seq`. An overwritten sequence (`seq < oldest`) reads as `None`, never as the newer entry that reused its slot. A future sequence (`seq ≥ next_seq`) also reads as `None`. Reading changes nothing.
5. **Entries come back in sequence order:** `entries` returns the retained entries oldest first, however many times the ring has wrapped and wherever the slots happen to lie. Slot order is never visible.

Contracts talk about the log through its *model* — the retained values in sequence order — plus `oldest`, `next_seq`, and `lookup` in `specs/`, never about ring-buffer slots. Reviewing `oldest_of` and `lookup` is reviewing the contract: if `lookup` dropped its range check, every ensures clause would prove a log that hands back overwritten entries as if they were still there.

## What the proof must show

- The wraparound congruence is the core fact: when the log is full, `next_seq ≡ oldest + capacity`, so `next_seq mod capacity ≡ oldest mod capacity` — the append write lands exactly in the oldest entry's slot. Overwriting the oldest needs no special case in the code, and the proof shows why.
- `append`'s model equation splits on fullness: not full, the model grows by one at the end; full, the oldest value falls off the front as the new one joins the back. Both arms are an induction on the retained count over `entries_from`, the same shape as bounded-queue's push lemma; arithmetic tactics alone do not close it, and the proof file says so.
- The ghost invariant (`well_formed`: capacity > 0, length is `min(next_seq, capacity)`, `oldest + length ≡ next_seq`, the model holds exactly `length` values) discharges every index obligation — a remainder modulo capacity is below capacity, and capacity is positive so the modulo is defined. The one standard-library fact relied on is the allocation bound (capacity is an allocated Vec's length, so a sequence below it fits in `usize`), named in the proof file.
- Never-reused sequences rest on `append`'s requires clause: sequence numbers are u64, so the caller must not append once `next_seq` reaches the u64 maximum. That bound is what makes `next_seq + 1` overflow-free and the strictly-increasing clause a theorem instead of an assumption. At one append per nanosecond it is roughly 585 years away, but the contract states it rather than assuming it away.
- The overwritten-read clause is discharged by branch order: `read` checks the retained window before touching the buffer, so the proof never has to reason about what a reused slot contains. Inside the window, identifying the model's element at `seq - oldest` with slot `seq mod capacity` is an induction on `seq - oldest`.

## Layout

- `ring_log.rattle` — `RingLog`, `new`, `append`, `read`, `entries`, `oldest_seq`, `next_seq`, `length`, and the shared `oldest_of` helper, with contracts. Ring buffer over a `Vec<u64>` allocated once at capacity; entry `s` lives in slot `s % capacity`.
- `specs/Lib.antt` — `capacity`, `next_seq`, `oldest_of`, `oldest`, `length_of`, `length`, `model`, `entries_from`, `lookup`, `tail_or_empty`, `list_of`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the wraparound congruence and the two inductions the model equations need.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/ring_log.py` implements this log under contractcheck, checked against an independent list-based oracle over seeded random operation sequences (30 trials × 300 operations, capacities 1–8, reads spanning overwritten to future sequences) plus a 5,000-append run at capacity 4, with a deliberately stale-reading variant — `read` going straight to the slot with no retained-range check — shown being caught by the read clause. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`ring_log.rattle`) | Python (`../../demos/ring_log.py`) |
| --- | --- |
| `specs.model` — retained values in sequence order | `_model(log)` — retained `(sequence, value)` pairs in sequence order |
| `specs.oldest_of next capacity` — `max(0, next - capacity)` | `_oldest(log)` — `max(0, next_seq - capacity)` |
| `specs.lookup` — entry iff `oldest ≤ seq < next_seq`, else `None` | `_read_ok(...)` ensures clause, including overwritten and future both `None` |
| `append` ensures: result is old `next_seq`, new `next_seq` is old + 1, model grows or drops its oldest | `_append_ok(...)` ensures clause, including result not among the previously retained sequences |
| `entries` ensures: result list is the model, oldest first | `_entries_ok(...)` ensures clause, sequences exactly `oldest .. next_seq - 1` |
| `oldest_seq` / `next_seq` ensures: the derived window bounds | `oldest_seq()` / `next_seq()` ensures clauses, including state-unchanged |
| u64 values and sequences — negatives impossible by type, append requires `next_seq` below the u64 maximum | `@requires` clauses reject out-of-range values and negative sequences; Python sequences are unbounded, so no maximum-sequence clause is needed |

The last rows are the honest differences: the Rattle program's sequence numbers are u64, so its `append` carries a no-overflow requires clause the Python demo does not need, and its `entries` returns values in sequence order (their sequences are `oldest, oldest + 1, ...` by the contract) while the Python demo returns `(sequence, value)` pairs so the order is visible in the value itself. The contract shape — fixed capacity, strictly increasing sequences never reused, oldest = `max(0, next_seq - capacity)`, read if and only if retained, entries in sequence order — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/ring_log.py
```
