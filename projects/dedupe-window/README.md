# dedupe-window

A bounded-memory duplicate detector for message/event IDs — it remembers the last N distinct IDs accepted, in first-acceptance (FIFO) order, and reports whether an ID is already among them — for at-least-once delivery, where a duplicate processed twice is a bug, but remembering every ID ever seen is a memory leak with a contract-shaped excuse.

## The contract, in plain English

Clause by clause:

1. **Bounded distinct window:** the capacity N is an integer of at least 1, fixed at construction. The detector holds distinct IDs only, in first-acceptance order, oldest first, and `size()` — the number of distinct IDs currently held — never exceeds the capacity, however many IDs have been seen. Memory is bounded by the capacity, not by the history.
2. **A new ID is accepted and recorded:** `check_and_add(message_id)` returns False exactly when the ID is not currently held, and records it as the newest held ID. If the window was not full the size rises by exactly one; a just-added ID is therefore reported as a duplicate on an immediate re-check.
3. **A duplicate is reported and changes no position:** `check_and_add` returns True exactly when the ID is currently held, and a duplicate check does not refresh the ID's position — the held IDs, their order, the size, and the eviction count are all unchanged; only the duplicate counter rises by one. This is FIFO, not LRU: re-checking a duplicate never extends its life, so a hot duplicate cannot pin itself in the window forever.
4. **FIFO eviction, and the honest bounded-memory limit:** when a new ID arrives at a full window, exactly the oldest held ID is evicted to make room and the size stays at the capacity. An ID is guaranteed to be reported as a duplicate only while it is among the last N distinct IDs accepted: after N − 1 newer distinct IDs it is still held (as the oldest), the Nth newer distinct ID evicts it, and from then on it may be accepted again as new. Duplicate checks do not count towards that N, because they insert nothing. Forgetting an evicted ID is the stated price of bounded memory, not a bug.
5. **Accounting:** `stats()` is `(accepted, duplicates, evicted)` since construction or the last reset. `accepted == size() + evicted` at all times — every accepted ID is either still held or was evicted — and `accepted + duplicates` is exactly the number of `check_and_add` calls. A rejected (invalid) call counts in none of them.
6. **Queries are exact and pure:** `contains(message_id)` is True exactly when the ID is currently held, and asking records nothing and refreshes nothing — a `contains` on a new ID does not make a later `check_and_add` of it a duplicate. `snapshot()` is the held IDs oldest first, `size()` is its length, and `capacity()` is the fixed capacity. None of the queries changes the model.
7. **Reset and invalid input:** `reset()` clears the held IDs and all three counters, leaving the capacity unchanged, so an ID held before the reset is accepted as new after it. Construction rejects a non-integer capacity and a capacity below 1. `check_and_add` and `contains` reject an ID that is not an integer in [0, 2^64 − 1], raising `ValueError` and changing nothing, counters included.

Contracts talk about the detector through its *model* — the `(held IDs oldest first, accepted, duplicates, evicted)` tuple — plus `member`, `drop_oldest`, `distinct`, and `after_check` in `specs/`, never about field layout. Reviewing those definitions is reviewing the contract: if the duplicate arm of `after_check` moved the ID to the newest end, every ensures clause would prove an LRU detector whose hot duplicates never age out; if the full arm dropped the newest ID instead of the oldest, the clauses would prove a detector that forgets recent IDs first.

## What the proof must show

- Membership is the whole definition: the scan returns true exactly when the ID is in the held list (`member`, induction on the list). Held means duplicate; not held — never seen, evicted, or cleared by reset — means new. There is no other memory to consult.
- Appending a non-member to a distinct list gives a distinct list one longer, old order kept, new ID newest (induction), which is the not-full arm and the size rising by exactly one; dropping the head of a full list and appending restores the length to the capacity, which is the eviction arm and the capacity bound.
- The eviction boundary: an accepted ID leaves the list only by being the head at a full-window append, and each newer distinct ID accepted after it moves it one position towards the head while duplicates move nothing — so after N − 1 newer distinct IDs it is the head and still held, and the Nth drops it (induction over the accepted sequence on the model equation).
- Accounting is the model equation read arm by arm: each arm increments exactly one counter, and the accepted arm's length change — plus one, or drop-then-append for net zero with evicted plus one — preserves `accepted = size + evicted`.
- No-overflow rests on the requires clauses: `check_and_add` requires headroom on the three counters. The scans stop at the Vec's length, and eviction only happens at a full window of capacity at least 1, so the head dropped always exists.

## Failure modes and limits

- **Bounded memory means bounded guarantee:** detection is exact only within the last N distinct IDs. A duplicate arriving after N newer distinct IDs have been accepted is accepted again and will be processed twice; that is the contract, stated in clause 4, not a defect. Callers who need a longer guarantee must raise N (and pay the memory) or keep a durable dedupe store; sizing N against the real redelivery delay, in distinct IDs, is the caller's engineering.
- **FIFO, not LRU, by design:** a duplicate check does not refresh position, so an ID redelivered constantly still ages out after N newer distinct IDs and is then accepted once more. If the workload wants hot IDs kept, that is a different structure with a different contract (and its own failure mode: a hot duplicate pinning itself forever); this one guarantees eviction order by first acceptance, which is what makes the N-boundary in clause 4 stateable at all.
- **IDs are integers:** the detector takes u64 IDs. A caller with string message IDs hashes or numbers them first, and that mapping — including any collision in it, which makes two different messages look like duplicates of each other — is the caller's. The contract is about the IDs handed in, not about the messages behind them.
- **No time dimension:** eviction is by count of distinct IDs, not by age. A quiet period evicts nothing, so an ID can be reported duplicate long after it arrived; a burst of N distinct IDs evicts everything before it at once, however recent. Callers who need a time window need a different structure (a TTL cache is the neighbouring project).
- **One detector, one stream:** there are no per-key windows. Dedupe per producer or per topic is one detector each, and the memory bound multiplies accordingly.
- **Restart is not covered:** state is in memory. A restarted detector starts empty, so every ID redelivered across the restart is accepted as new, unless the caller persists the model itself. `reset()` forgets everything on purpose and is the same hazard, deliberately invoked.
- **No thread safety:** checking membership and recording are separate steps, so two threads checking the same new ID into one detector without a lock can both be told it is new. The contract is for one caller at a time, or a lock around each call.

## Layout

- `dedupe_window.rattle` — `DedupeWindow`, `new`, `check_and_add`, `contains`, `size`, `capacity`, `snapshot`, `stats`, `reset`, with contracts, plus the `held` membership scan and `without_oldest` eviction helpers. Fixed capacity, held IDs oldest first, three counters.
- `specs/Lib.antt` — `capacity`, `ids`, `accepted`, `duplicates`, `evicted`, `model`, `size`, `stats`, `member`, `drop_oldest`, `distinct`, `after_check`, `check_result`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the membership-scan, append-distinct, and eviction-boundary inductions.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/dedupe_window.py` implements this detector under contractcheck (7 contract clauses registered, 8 of 8 contract examples passing), checked against an independent oracle (held IDs in a plain list, membership by scan, eviction by popping the front — the naive definition, no shared code) over a seeded property test — 50 trials × 250 random operations (12,500 operations: `check_and_add`, `contains`, pure queries, invalid IDs, and resets) at capacities 1–8 with an ID pool only about twice the capacity, model asserted after every operation — exercising 5,961 accepted IDs, 2,178 duplicates, 3,941 evictions, 2,262 IDs re-accepted after eviction, 518 `contains` hits and 1,403 misses, 1,243 pure queries, 590 invalid-ID rejections with the model unchanged, and 607 resets — with three deliberately broken variants, an unbounded set that never evicts, a detector evicting the newest ID instead of the oldest, and a detector refreshing position on a duplicate, shown being caught by the check_and_add clause. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`dedupe_window.rattle`) | Python (`../../demos/dedupe_window.py`) |
| --- | --- |
| `specs.model` — (held IDs, accepted, duplicates, evicted) | `_model(detector)` — the same tuple, with the fixed capacity checked alongside it in every clause |
| `specs.after_check` — duplicate arm leaves the list untouched, full arm drops the head then appends | `_after_check` — the same three arms; the check_and_add clause compares result, held order, and all three counters against it on every call |
| IDs are `u64` by type; capacity at least 1 is a requires clause | IDs outside [0, 2^64 − 1] raise `ValueError` and change nothing; capacity below 1 or non-integer raises at construction |
| `stats` returns the counter triple | `stats()` returns the same triple, with `accepted == size() + evicted` checked in the clause |

The integer row is the honest difference in range: Python integers are unbounded, so the demo checks the u64 range explicitly, while the Rattle program carries it in the type. The contract shape — bounded distinct window, FIFO eviction, no refresh on duplicate, an evicted ID accepted again — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/dedupe_window.py
```
