# semaphore

A counting semaphore, where releasing a permit nobody holds — inflating availability above capacity so more holders get in than the capacity allows — is a contract violation, not a concurrency bug to find under load.

## The contract, in plain English

Clause by clause:

1. **Fixed capacity, starting full:** a new semaphore has `available == capacity` and `held == 0`. Capacity is at least 1 and never changes; every operation carries that as a clause.
2. **Permits bounded and conserved:** at all times `0 ≤ available ≤ capacity`, `0 ≤ held ≤ capacity`, and `available + held == capacity`. No operation creates or destroys a permit. Held is derived (`capacity − available`), never stored, so it cannot disagree with available.
3. **Acquire is non-blocking and atomic:** `try_acquire` succeeds exactly when a permit is available, taking one; at zero permits it fails and changes nothing — it never waits and never goes negative. `try_acquire_n(n)` succeeds exactly when at least n permits are available and takes all n, or fails and takes none; there is no partial take. Asking for more than the capacity can never succeed, even when the semaphore is full.
4. **Release is pairing accounting, over-release rejected whole:** `release` succeeds exactly when a permit is held, returning one; `release_n(n)` succeeds exactly when at least n permits are held, returning all n. An over-release — offering back more permits than are held, including releasing the same permit twice — is rejected whole and changes nothing: never clamped to capacity, never partly applied. That rejection is what keeps permits from being inflated above capacity.
5. **The pairing accounts balance:** `acquired_total == released_total + held + forgotten_total` at all times. Every permit ever acquired has been released, is still held, or was forgotten by a reset. The lifetime counters are part of the model, not decoration: they are what makes pairing a clause instead of a comment.
6. **Reset forgets held permits, honestly:** `reset` restores full availability, returns how many held permits it forgot, and moves exactly those into `forgotten_total`; the acquired and released counters do not move. A pre-reset holder releasing afterwards is an over-release and is rejected, unless permits have been acquired since the reset — reset forgets holders, it does not rewrite history.

Contracts talk about the semaphore through its *model* — the `(available, held, acquired_total, released_total, forgotten_total)` tuple — plus `acquire_model`, `release_model`, and `reset_model` in `specs/`, never about field layout. Reviewing `acquire_model` and `release_model` is reviewing the contract: if `acquire_model` took permits when fewer than n were available, every ensures clause would prove a semaphore that admits holders it has no permits for; if `release_model` clamped an over-release instead of rejecting it whole, every clause would prove a semaphore whose permits inflate whenever a holder releases twice.

## What the proof must show

- The acquire case split is one comparison: enough available, and exactly n permits move from available to held with the counter saying so; not enough, and the model is the identity — that identity arm is what "non-blocking, atomic, fails and changes nothing" means, and it covers n above capacity because the invariant keeps available within capacity.
- The release case split is the mirror comparison against held: enough held, and `available + n` lands at most on capacity because `n ≤ held = capacity − available`; over-release, and the model is the identity again. There is no clamping arm in `release_model` for an implementation to match, so a clamping release could not discharge the obligation.
- The ghost invariant (`well_formed`: capacity positive, available within capacity, accounts balancing) discharges the arithmetic: held derived gives the bounds and the conservation equation by construction, and each operation moves two sides of the accounting identity by the same n, so it is preserved rather than re-established.
- No-overflow rests on the requires clauses: counters are u64, so each operation that grows a lifetime counter requires headroom for the growth. That bound is what makes the accounting identity exact instead of wrapping; the contract states it rather than assuming it away.
- There is no list induction anywhere in this project — no scans, no Vec — which is what makes it a counting exercise rather than a data-structure one. The obligations are two comparisons and bounded arithmetic, and the proof file says so.

## Failure modes and limits

- **Non-blocking only:** nothing here waits, queues waiters, or guarantees fairness. A caller that needs blocking behaviour must retry or wait outside this contract, and two callers racing to retry have no order guarantee — the contract says who got a permit, not who should have.
- **No ownership:** permits are counts, not tokens. The semaphore cannot tell whether the caller releasing a permit is the holder who acquired it, only whether enough permits are held in total; one holder releasing another's permit balances the counts and breaks the caller's logic, invisibly to this contract.
- **No thread safety:** acquire and release are separate calls, so two threads sharing a semaphore without a lock can interleave between the check and the update. The contract is for one caller at a time, or a lock around each call — the atomicity here is per call, not across threads.
- **Reset is administrative, not safe:** resetting while holders are active forgets them; their later releases are over-releases (rejected, changing nothing) unless new acquires have since made room, in which case a stale release silently returns a new holder's permit. Callers should reset only when no holder is active, and the returned forgotten count is how they check.
- **Lifetime counters are u64 in Rattle:** after 2⁶⁴−1 lifetime acquires (or releases, or forgotten permits) the requires clauses stop admitting operations; the remedy is a new semaphore, since reset deliberately does not clear the counters. The Python demo's counters are unbounded.

## Layout

- `semaphore.rattle` — `Semaphore`, `new`, `try_acquire`, `try_acquire_n`, `release`, `release_n`, `reset`, `available`, `held`, `capacity`, with contracts. Capacity, available count, and the three lifetime counters; held derived, no stored copy.
- `specs/Lib.antt` — `capacity`, `available`, `held`, counters, `model`, `acquire_result`, `acquire_model`, `release_result`, `release_model`, `reset_model`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the acquire and release case splits and the over-release identity arm.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/semaphore.py` implements this semaphore under contractcheck, checked against an independent oracle (plain dict arithmetic, held recomputed from the dict, no shared code) over a seeded property test — 200 trials × 100 random operations (20,000 operations: single and multi-permit acquires and releases with counts running past capacity, and resets) at capacities 1–6, the invariant and accounting identity asserted after every operation; the run exercised 5,839 successful acquires, 5,136 failed acquires, 3,962 successful releases, 4,078 rejected over-releases, and 985 resets forgetting 1,633 held permits — with two deliberately broken variants, an over-release that inflates permits above capacity and an acquire at zero that goes negative, shown being caught by the release and acquire clauses. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`semaphore.rattle`) | Python (`../../demos/semaphore.py`) |
| --- | --- |
| `specs.model` — (available, held, acquired, released, forgotten) | `_model(semaphore)` — the same tuple, same order |
| `specs.acquire_result` / `specs.acquire_model` — take n iff available ≥ n; failure is the identity | `_acquire_ok(...)` ensures clauses for `try_acquire` and `try_acquire_n` |
| `specs.release_result` / `specs.release_model` — return n iff held ≥ n; over-release is the identity, never clamped | `_release_ok(...)` ensures clauses for `release` and `release_n` |
| `specs.reset_model` — full availability, held permits into forgotten, result is the forgotten count | `_reset_ok(...)` ensures clause |
| `specs.well_formed` — capacity positive, available within capacity, accounts balance | `_well_formed(...)` checked in every ensures clause |
| u64 counters — operations require counter headroom | `@requires` clauses bound n to 1..=u64 max; Python counters are unbounded, so no headroom clause is needed |

The last row is the honest difference: the Rattle program's lifetime counters are u64, so its operations carry no-overflow requires clauses the Python demo does not need. The contract shape — bounded and conserved permits, non-blocking atomic acquire, over-release rejected whole, accounts balancing, reset forgetting held permits — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/semaphore.py
```
