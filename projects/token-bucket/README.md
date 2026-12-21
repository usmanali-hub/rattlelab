# token-bucket

A token-bucket rate limiter where the fairness rules are contracts, not comments.

## The contract, in plain English

- **Tokens stay in range:** the token count is never negative and never above the capacity, after every operation.
- **Refill is proportional and capped:** refilling adds `rate × elapsed_seconds` tokens, but the count never rises above the capacity, and refill never removes tokens.
- **Acquire is exact:** `try_acquire(n)` succeeds if and only if at least `n` tokens are available (after refill), and on success the count drops by exactly `n` — no more, no less.
- **Failure changes nothing:** a failed `try_acquire` deducts nothing and leaves the bucket exactly as it was, refill bookkeeping included. Elapsed time is not lost or double counted by a rejected request; it is still there for the next call.
- **Time only moves forward:** every operation requires that `now` is not earlier than the last refill time. A backwards clock is a caller error the contract refuses, not a case the code guesses at.
- **A new bucket starts full:** a fresh limiter admits a full burst before it starts throttling.

Contracts talk about the bucket through its *model* — the available token count at a given time, computed from the stored count, the rate, and the elapsed time — never about the stored fields directly. The proof's job is to show the stored fields always realize the model.

## What the proof must show

- The capped refill arithmetic is the core: the code computes `min(capacity, tokens + rate × elapsed)` without ever forming a product that could overflow, by comparing `elapsed` against `(capacity − tokens) / rate` before multiplying. The two integer-division facts that make the branches match the model are named in the proof file.
- The ghost invariant (`well_formed`: capacity > 0, rate > 0, stored count ≤ capacity), together with the monotonic-clock precondition, discharges every arithmetic obligation: no underflow on `now − last` or `capacity − tokens`, no division by zero, no overflow on the refill product or sum, no underflow on the acquire subtraction.
- `try_acquire`'s success-iff needs no search: the result is `true` in exactly the branch whose fact is `n ≤ available`.
- Failure atomicity holds by construction: the failure return precedes any mutation, so a rejected acquire leaves the stored count and the refill clock untouched.

## Layout

- `token_bucket.rattle` — `TokenBucket`, `new`, `available`, `refill`, `try_acquire`, and the shared `refill_level` capped-add, with contracts.
- `specs/Lib.antt` — `capacity`, `rate`, `tokens`, `last`, `refilled`, `available`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the two integer-division facts the refill arithmetic relies on.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/token_bucket.py` implements this limiter under contractcheck with an injectable clock, checked against an independent reference model over seeded random operation sequences. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`token_bucket.rattle`) | Python (`../../demos/token_bucket.py`) |
| --- | --- |
| `specs.available b now` — the model | `_available(bucket, now)` — `min(capacity, tokens + rate × (now − last))` |
| `requires { last ≤ now }` on every operation | `@requires` monotonic-clock clause; a backwards clock raises `ContractViolation` |
| `requires { 0 < n }` on `try_acquire` | `@requires(lambda self, n: n > 0)`; zero or negative acquires raise `ContractViolation` |
| `try_acquire` ensures: success deducts exactly `n`, failure is `self.new ≡ self.old` | `_acquire_ok(...)` ensures clause, including the full state-equality check on failure |
| `refill` ensures: new count is the available count, never less, never above capacity | `_refill_ok(...)` ensures clause |
| `available` ensures: result is the model, within `[stored, capacity]`, no mutation | `tokens()` ensures clause, including state-unchanged |
| u64 whole tokens per whole second | exact `Fraction` arithmetic, so fractional rates and sub-second clocks check exactly |

The last row is the one honest difference: the Rattle program counts whole tokens per whole second (u64, with the overflow obligations that brings), while the Python demo uses exact rational arithmetic. The contract shape — bounds, proportional capped refill, exact deduction, failure atomicity, monotonic time — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/token_bucket.py
```
