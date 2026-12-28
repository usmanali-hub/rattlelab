# lease-manager

Leases on named resources, held by named holders, on an integer logical clock — where a stale holder releasing or renewing over a successor's lease is a contract violation, not a split-brain incident to find in production.

## The contract, in plain English

Clause by clause:

1. **Clock and expiry:** time starts at 0 and moves only by `advance(delta)`, `delta >= 0`, by exactly `delta`. A lease acquired or renewed at `now` with `ttl` expires at `now + ttl` and is live exactly while `now < expiry`; at the expiry tick it is already dead.
2. **Exclusivity:** `acquire(resource, holder, ttl)` succeeds exactly when the resource has no live lease (absent, expired, or released). Success records the holder, expiry `now + ttl`, and a fresh fencing generation greater than every generation issued before, and returns that generation. Failure — a live lease held by anyone, including the caller — returns `None` and changes nothing, generation counter included.
3. **Expiry frees:** once the clock reaches the expiry tick, the resource is acquirable by anyone, the old holder keeps no rights, and `holder()` reports `None`. Expiry is lazy in storage and exact in observation: a dead lease is never reported live and never blocks an acquire.
4. **Renew only by the current holder, before expiry:** `renew` succeeds exactly when a live lease on the resource is held by the caller with the presented generation; success sets the expiry to `now + ttl` (from the renew time, even if that is sooner than the old expiry — renew restates the lease, it does not promise extension) with holder and generation unchanged. A non-holder, a wrong or stale generation, an expired lease, or no lease returns `False` and changes nothing. Renewing after expiry is not a resurrection: the caller must acquire again and take a new generation.
5. **Release only by the current holder:** `release` succeeds exactly when a live lease is held by the caller with the presented generation; success removes it and the resource is immediately acquirable. A stale holder — lease expired and since taken by a successor, even a successor with the same holder id but a newer generation — cannot release the successor's lease; neither can a non-holder, a wrong generation, or a release after expiry. Failure returns `False` and changes nothing.
6. **Queries report exactly and mutate nothing:** `holder(resource)` is the live holder or `None`; `snapshot()` is exactly the live leases as `(resource, holder, generation, expiry)` sorted by resource; `now()` is the clock. Asking does not purge, renew, or free.
7. **Accounting:** generations are issued in strictly increasing order, one per successful acquire, never reused across release, expiry, or reacquisition, so a generation names one lease for all time. At most one lease is stored per resource. Every failed operation changes nothing at all, clock and generation counter included. Resource, holder, and generation are u64 and `ttl >= 1`; bad arguments raise and change nothing, and advancing backwards is a contract violation, not a clamp.

Contracts talk about the manager through its *model* — the `(now, next_generation, stored leases)` tuple — plus `after_acquire`, `after_renew`, and `after_release` in `specs/`, never about field layout. Reviewing those three definitions is reviewing the contract: if `after_renew` omitted the expiry test, every ensures clause would prove a manager that resurrects dead leases; if `after_release` omitted the holder and generation tests, every clause would prove a manager where a stale holder frees a successor's lease.

## What the proof must show

- The fencing lemma first: a fresh generation is the counter, every stored generation is below the counter (`well_formed`), and the counter only steps on a landed acquire and never resets — so a fresh generation exceeds every token ever issued, and no stale holder's generation can match a successor's lease. The stale-release and stale-renew arms are this lemma applied to the generation test.
- The `acquire` case split is the stored lease against the clock: live (blocked, model identity, no generation consumed), expired (replaced under a fresh generation), absent (placed under a fresh generation). There is no branch where a live lease is displaced, whoever asks.
- The `renew` and `release` case splits are their three tests — live, holder matches, generation matches. Any failure is the model identity; the expired arm of renew is the no-resurrection clause, and the generation-mismatch arm of release is the stale-holder clause, including the same-holder-id successor.
- The ghost invariant (`well_formed`: stored leases sorted by resource with at most one per resource, generations positive, distinct, and below the counter) discharges the frame properties: `place` and `without` touch only their resource, so unrelated leases are untouched by every operation.
- No-overflow rests on the requires clauses: `now + ttl`, `now + delta`, and the counter step must fit u64. The contract states those bounds rather than assuming them away.

## Failure modes and limits

- **Expiry is only as good as the clock:** the contract sees integer ticks advanced by the caller. A holder that stops advancing time holds its lease forever in logical time; a caller that jumps the clock expires leases early. Mapping ticks to wall time, and deciding who may advance, is the caller's job.
- **A lease is not a lock on the resource itself:** exclusivity here is bookkeeping. A stale holder that ignores its failed renew and keeps writing to the real resource is stopped only if the resource checks the fencing generation — which is exactly what the generation is for, and exactly what this contract cannot enforce downstream.
- **Renew can shorten:** renew restates expiry to `now + ttl` even when that is sooner than the current expiry. A caller that renews with a short ttl by mistake gives the lease up early; the contract states this rather than silently taking the maximum, so the behaviour is checkable instead of surprising.
- **No waiting, no queue:** a blocked acquire returns `None` at once. Fairness between contenders, backoff, and retry policy are the caller's; nothing here promises the next acquirer is the one that waited longest.
- **Restart is not covered:** state is in memory. A restarted manager reissues generations from 1 and has forgotten every live lease, so two managers over the same resources are not coordinated. Persisting the model — clock, counter, and leases — across restarts is the caller's job; this contract is for one manager lifetime.
- **No thread safety:** acquire checks and places as separate steps, so two threads sharing a manager without a lock can interleave. The contract is for one caller at a time, or a lock around each call.
- **Holder ids are unauthenticated:** any caller can present any holder id; the generation is the proof of current ownership, and it is only as secret as the caller keeps it. This is an exclusivity and staleness contract, not an authentication one.

## Layout

- `lease_manager.rattle` — `Lease`, `LeaseManager`, `new`, `acquire`, `renew`, `release`, `advance`, `holder`, `snapshot`, `now`, with contracts. Logical clock, next fencing generation, stored leases sorted by resource.
- `specs/Lib.antt` — `now`, `next_generation`, `leases`, `model`, `stored`, `is_live`, `live`, `place`, `without`, `acquired_on_acquire`, `after_acquire`, `renewed_on_renew`, `after_renew`, `released_on_release`, `after_release`, `after_advance`, `holder_of`, `snapshot_of`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the fencing lemma and the stale-holder arms.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/lease_manager.py` implements this manager under contractcheck (7 contract clauses registered, 8 of 8 contract examples passing), checked against an independent oracle (plain dict arithmetic, no shared code) over a seeded property test — 50 trials × 250 random operations (12,500 operations: acquires, renews, releases, clock advances, holder queries) over 4 resources and 4 holders with presented generations drawn around the issued range so stale and wrong tokens are common; the run exercised 2,040 successful acquires, 2,294 blocked acquires, 633 renews, 1,907 failed renews, 518 releases, 1,403 failed releases, and 1,865 advances, 882 of them crossing at least one expiry, with exclusivity and generation distinctness asserted directly after every operation — with two deliberately broken variants, a renew with no expiry check that resurrects dead leases and a release with no holder or generation check that lets a stale holder free a successor's lease, shown being caught by the renew and release clauses. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`lease_manager.rattle`) | Python (`../../demos/lease_manager.py`) |
| --- | --- |
| `specs.model` — (now, next_generation, stored leases) | `_model(manager)` — the same tuple, same order |
| `specs.after_acquire` / `after_renew` / `after_release` — blocked and failed operations are the identity; landed operations place or remove exactly one lease | `_acquire_ok` / `_renew_ok` / `_release_ok` ensures clauses computing the expected model from the old one |
| `specs.is_live` — live exactly while `now < expiry` | The same comparison in every clause helper and in `holder`/`snapshot`; at the expiry tick the lease is dead |
| `specs.well_formed` — resources sorted and distinct, generations positive, distinct, below the counter | `_well_formed(...)` checked in the acquire/renew/release/advance ensures clauses |
| Bounds stated as requires clauses (ttl > 0, `now + ttl` and the counter step fit u64) | Bad ids and ttl raise `ValueError` and change nothing; overflow raises `OverflowError` only on the path that would actually overflow — a blocked acquire returns `None` even at the clock's edge; advancing backwards is a contract violation |

The last row is the honest difference: the Rattle program states its bounds as requires clauses unconditionally, while the Python demo raises on the paths that would break them. The contract shape — exclusivity, expiry freeing, renew and release only by the current holder with the current generation, stale holders powerless — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/lease_manager.py
```
