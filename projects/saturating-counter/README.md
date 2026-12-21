# saturating-counter

A bounded counter that clamps at its bounds and never wraps, where the clamp rules are contracts, not comments.

## The contract, in plain English

- **Value stays in range:** the value is always within `[0, MAX]` — after every operation, `0 ≤ value ≤ MAX`. `MAX` never changes after construction.
- **`add(n)` clamps at the top:** the new value is `min(old + n, MAX)`. Adding past the bound lands exactly on `MAX`, never beyond it.
- **`sub(n)` clamps at the bottom:** the new value is `max(old - n, 0)`. Subtracting past zero lands exactly on `0`.
- **Zero operations change nothing:** `add(0)` and `sub(0)` leave the value exactly as it was.
- **Add-then-subtract round-trips when nothing saturated:** if `old + n ≤ MAX` (the add did not clamp), then `add(n)` followed by `sub(n)` returns the original value. The precondition is part of the contract, stated honestly: at `MAX`, `add(5)` then `sub(5)` gives `MAX - 5`, not `MAX`, because the add clamped and the clamped amount is gone. Saturation loses information by design; the contract says exactly when the round-trip holds instead of claiming it always does.
- **Incrementing at `MAX` stays at `MAX`:** `increment` on a full counter returns `MAX`. There is no wrap to `0`, ever. That is the whole difference between saturating and modular arithmetic, and the contract states it as its own clause. Symmetrically, `decrement` at `0` stays at `0`.

Contracts talk about the counter through its *model* — the mathematical clamp functions `sat_add` and `sat_sub` in `specs/` — never about the stored fields directly. Reviewing those two definitions is reviewing the contract: if `sat_add` reduced modulo `MAX + 1` instead of clamping, every ensures clause would prove a wrapping counter correct.

## What the proof must show

- The capped addition is the core: the code computes `min(MAX, value + n)` without ever forming a sum that could overflow, by comparing `n` against the headroom `MAX - value` before adding. Each branch's fact matches one arm of the spec definition, and the clamp arm returning `MAX` itself is the no-wrap guarantee.
- The ghost invariant (`well_formed`: `value ≤ MAX`) discharges every arithmetic obligation: no underflow on `MAX - value`, no overflow on the capped sum, no underflow on `value - n` in the branch where `n ≤ value`. `MAX` needs no positivity condition — a counter with `MAX = 0` sits at `0` and every operation leaves it there, with no special case.
- The zero no-ops need no separate argument: `n = 0` lands in the unclamped branch of each helper and returns `value + 0` / `value - 0`.
- `increment`'s no-wrap clause is one branch fact: at `value = MAX` the headroom is `0 < 1`, so the clamp branch returns `MAX`.
- The round-trip wrapper composes `add`'s and `sub`'s clauses under its no-saturation precondition (`value + n ≤ MAX`); the proof file records why the precondition is necessary, with the at-`MAX` counterexample.

## Layout

- `saturating_counter.rattle` — `SaturatingCounter`, `new`, `value`, `add`, `sub`, `increment`, `decrement`, the shared `sat_add`/`sat_sub` clamp helpers, and the `add_sub_roundtrip` wrapper, with contracts.
- `specs/Lib.antt` — `value`, `max`, `sat_add`, `sat_sub`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including why the round-trip precondition cannot be dropped.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware. Nothing here is proven; the contracts are runtime-checked today, as below.

The same contracts run today as runtime checks: `../../demos/saturating_counter.py` implements this counter under contractcheck, checked against an independent reference model over seeded random operation sequences, with a deliberately wrapping (modulo) variant shown being caught by the clamp clause. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## How the Rattle contracts map to the Python demo

| Rattle (`saturating_counter.rattle`) | Python (`../../demos/saturating_counter.py`) |
| --- | --- |
| `specs.sat_add value max n` — the model | `_sat_add(value, maximum, n)` — `min(maximum, value + n)` |
| `specs.sat_sub value n` — the model | `_sat_sub(value, n)` — `max(value - n, 0)` |
| `add` ensures: result is `sat_add`, value in range, `MAX` unchanged | `_add_ok(...)` ensures clause |
| `sub` ensures: result is `sat_sub`, value in range, `MAX` unchanged | `_sub_ok(...)` ensures clause |
| `increment` ensures: at `MAX`, result is `MAX` (no wrap) | `_increment_ok(...)` ensures clause, including the explicit no-wrap check |
| `value` ensures: result is the value, within `[0, MAX]`, no mutation | `value()` ensures clause, including state-unchanged |
| u64 amounts — negative amounts impossible by type | `@requires(lambda self, n: n >= 0)`; negative amounts raise `ContractViolation` |
| `add_sub_roundtrip` requires `value + n ≤ MAX` | `example_add_sub_roundtrip_without_saturation` plus `example_saturation_breaks_roundtrip_honestly`, which shows the counterexample the precondition excludes |

The last rows are the honest differences: the Rattle program's amounts are u64 (a single add is at most 2^64 − 1, and negativity is excluded by the type), while the Python demo's integers are unbounded, so its large-add examples use amounts past u64 and its no-negatives rule is a runtime requires clause. The contract shape — bounds, clamp at both ends, zero no-ops, conditional round-trip, no wrap at `MAX` — is the same in both.

## Run the runtime check today

```bash
python -m contractcheck check demos/saturating_counter.py
```
