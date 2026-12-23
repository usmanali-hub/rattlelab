# ttl-cache

A capacity-bounded cache with per-entry expiry, where an expired entry answering a get is a contract violation, not a stale-read bug to find in production.

## The contract, in plain English

Clause by clause:

1. **Capacity is fixed, size is bounded:** the cache holds at most `capacity` stored entries, the capacity never changes after construction, and the stored size never exceeds it. The live size — what `size` and `len` report — counts only live entries, so it can be smaller than the stored size while expired entries wait to be purged.
2. **Live means `now < expiry`, exactly:** an entry put at logical time `now` with time-to-live `ttl` expires at `now + ttl`. It answers gets while the clock is before its expiry; at the expiry tick itself it is already expired. There is no grace tick and no rounding: time is integer ticks on a logical clock.
3. **`get(key)` returns the value if and only if a live entry is stored:** an expired entry reads as `None`, never as its stored value, and the get that finds it dead drops it. An absent key also reads as `None` and changes nothing. A hit returns the value and makes the entry most-recently-used, without changing its value or expiry — reading keeps an entry in the cache, it does not keep it alive longer.
4. **Overwriting a live key refreshes value, expiry, and recency:** the new expiry is counted from the overwrite time, so the old expiry no longer applies, and the entry becomes most-recently-used. Overwriting an expired key is a fresh insert, not a refresh: the dead entry is purged like any other expired entry.
5. **Expired entries are purged before any live entry is evicted:** a `put` first drops every expired entry, whatever its recency. Only if the cache is still full of live entries and the key is new does it evict, and then it evicts the least-recently-used live entry and returns that entry's key. Every other put returns `None` — purging the dead is not an eviction and is not reported as one. An expired entry never causes a live one to be thrown out.
6. **Time only moves forward:** the logical clock starts at 0 and `advance(delta)` moves it forward by exactly `delta`, changing nothing else. Expiry is lazy: entries a jump carries past their expiry stay stored until a get or put touches them, but no get ever returns them.

Contracts talk about the cache through its *model* — the stored `(key, value, expiry)` triples in least- to most-recently-used order — plus `live_at`, `lookup`, `put_model`, and `get_model` in `specs/`, never about Vec indices or scan positions. Reviewing `live_at` and `put_model` is reviewing the contract: if `live_at` used `≤` where it uses `<`, every ensures clause would prove a cache that answers at the expiry tick; if `put_model` evicted before purging, every clause would prove a cache that throws out a live entry while a dead one keeps its slot.

## What the proof must show

- The purge-then-evict order is the core fact: `put`'s scan keeps exactly `kept_for_put` of the old model (live entries other than the put's key), and the eviction branch fires only when those kept entries number `capacity` — full of live entries, with the key not among them, since a live key was dropped by the scan and an expired one purged. That case split is what makes "expired first, then LRU" a theorem instead of a comment, and it is also why an overwrite can never evict: dropping the live key leaves kept at most `capacity - 1`.
- The scan equations are inductions on the stored entries: `live_of` and `remove_key` compose entry by entry to give `kept_for_put`, the rebuild-without-key loop is `remove_key`, and the rebuild-from-index-1 loop is `tail_or_empty`. Arithmetic tactics alone do not close the list equations, and the proof file says so.
- The ghost invariant (`well_formed`: capacity > 0, stored model within capacity, no key stored twice) discharges the eviction branch's index obligation — kept entries numbering `capacity` with capacity positive means a least-recently-used entry exists — and makes `find_entry` singular, so the entry a get refreshes is the only entry with that key. The one standard-library fact relied on is the allocation bound (the live count never exceeds the stored length, which capacity bounds), named in the proof file.
- The expiry boundary rests on branch order and one strict inequality: `get` checks `now < expiry` before returning the stored value, so at `now == expiry` the proof never has to reason about the value at all. `advance` needs no expiry work of its own: entries a jump expires become unreturnable because `lookup` tests the new, larger `now`, which is get's proof read at a later clock.
- No-overflow rests on the requires clauses: times are u64, so `put` requires `now + ttl` and `advance` requires `now + delta` to stay inside the clock. That bound is what makes expiry arithmetic exact instead of wrapping; the contract states it rather than assuming it away.

## Failure modes and limits

- **Logical clock, not wall time:** nothing here reads a real clock. If the caller never calls `advance`, nothing ever expires; if the caller advances in seconds while ttls were meant as minutes, everything expires early. The contract guarantees behaviour per tick, not that ticks mean what the caller thinks.
- **No thread safety:** `get` mutates (recency refresh, dropping the dead), so even reads need exclusive access. Two threads sharing a cache without a lock can interleave a purge with a lookup and break every clause above; the contract is for one caller at a time.
- **Eviction policy limits:** LRU is exact here because recency is position in a Vec, but that makes every operation a linear scan — fine for a contract exercise, wrong for a large cache. LRU also has its known weakness: a one-time scan through many keys evicts the whole working set, and a hit refreshes recency but not expiry, so a hot entry still dies on schedule.
- **Lazy expiry:** expired entries occupy stored slots until a get or put touches them, so stored size can sit at capacity while live size is far below it. No get returns them and the next put purges them before evicting, but memory is reclaimed on touch, not on expiry.
- **No negative or zero ttl:** `ttl` must be at least 1, so "store already-expired" and "never expires" are both inexpressible; a permanent entry needs a ttl large enough to outlive the run, stated by the caller.

## Layout

- `ttl_cache.rattle` — `Entry`, `TtlCache`, `new`, `put`, `get`, `advance`, `live_entries`, `size`, `now`, with contracts. Entries in a `Vec<Entry>` in least- to most-recently-used order; lookup is a scan, recency is position.
- `specs/Lib.antt` — `capacity`, `now`, `model`, `live_at`, `live_of`, `live_model`, `size`, `find_entry`, `lookup`, `remove_key`, `get_model`, `kept_for_put`, `put_model`, `evicted_of`, `head_key`, `tail_or_empty`, `no_dups`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the purge-then-evict case split and the scan inductions the model equations need.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/ttl_cache.py` implements this cache under contractcheck, checked against an independent dict-based oracle (recency as a counter stamp, no shared code) over seeded random operation sequences (40 trials × 250 operations = 10,000 operations, capacities 1–5, small key pool for overwrite and capacity pressure, time steps including jumps that expire everything at once), with two deliberately broken variants — a `get` with no expiry check returning expired values, and a `put` evicting the most-recently-used entry instead of the least — shown being caught by the get and put clauses. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`ttl_cache.rattle`) | Python (`../../demos/ttl_cache.py`) |
| --- | --- |
| `specs.model` — stored triples, least- to most-recently-used | `_model(cache)` — stored `(key, value, expiry)` triples in the same order |
| `specs.live_at` / `specs.live_of` — live exactly while `now < expiry` | `_live(model, now)` — entries with `now < expiry`, boundary at expiry excluded |
| `specs.put_model` / `specs.evicted_of` — purge expired, then evict LRU only if still full | `_put_ok(...)` ensures clause, including the returned evicted key and nothing expired left stored |
| `specs.lookup` / `specs.get_model` — value iff live, hit refreshes recency, dead entry dropped | `_get_ok(...)` ensures clause, including expired and absent both `None` |
| `advance` ensures: clock forward by delta, model untouched | `_advance_ok(...)` ensures clause, lazy expiry included |
| `live_entries` ensures: result list is the live model | `_live_entries_ok(...)` ensures clause, including state-unchanged |
| u64 times — `put`/`advance` require `now + ttl` / `now + delta` inside the clock | `@requires` clauses reject out-of-range keys, values, ttls, and deltas; Python times are unbounded, so no overflow clause is needed |

The last row is the honest difference: the Rattle program's times are u64, so its `put` and `advance` carry no-overflow requires clauses the Python demo does not need. The contract shape — fixed capacity, live exactly while `now < expiry`, expired never returned, overwrite refreshes expiry, expired purged before any live LRU eviction, logical time only forward — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/ttl_cache.py
```
