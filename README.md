# rattlelab

Projects built with Rattle, Anthropic's proof-carrying language.

Rattle is a Rust-like language where functions carry `requires`/`ensures` contracts that are proved in the AnTT proof assistant, with proofs carried down to the executable's bytes. Anthropic released it as a research preview on 2026-12-17, built for a world where LLMs write most code. rattlelab is a working collection of small Rattle projects: each one states its contract in plain English, writes the program in Rattle's style, and lists exactly what its proof must show.

## Projects

| Project | Contract in one line |
| --- | --- |
| [bounded-queue](projects/bounded-queue/) | Push on a full queue fails and changes nothing; pop returns the oldest element; size never exceeds capacity; push-then-pop on an empty queue returns the pushed value; pop on empty fails and changes nothing. |
| [token-bucket](projects/token-bucket/) | Tokens never negative, never above capacity; refill adds rate × elapsed, capped; acquire succeeds iff enough tokens and deducts exactly n; a failed acquire changes nothing; time never goes backwards. 7 contract clauses, runtime-checked. |
| [saturating-counter](projects/saturating-counter/) | Value always within [0, MAX]; add(n) gives min(old + n, MAX); sub(n) gives max(old − n, 0); add(0)/sub(0) change nothing; add-then-sub returns the original value when nothing saturated; increment at MAX stays at MAX, never wraps. 7 contract clauses, runtime-checked. |

bounded-queue, token-bucket, and saturating-counter are the three documented projects rattlelab needs before publishing. That milestone is now reached: three documented Rattle projects, each with its contract runtime-checked today.

Each project follows the Rattle crate layout (`src/`, `specs/`, `proofs/`) and its README states the contract in plain English, what the proof must show, and its honest status.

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

The saturating-counter demo registers 7 contract clauses and passes 8 of 8 contract examples: clamping at both bounds, no wrap on an overflowing add, the add-then-sub round-trip under its no-saturation precondition (with the saturating counterexample shown honestly), zero operations as no-ops, and large adds landing exactly on MAX. Its test suite runs the same seeded property shape — 30 trials × 200 random operations (adds, subs, increments, decrements) against an independent reference model — and shows a deliberately wrapping (modulo) `add` being caught by the clamp clause. Tests: `pytest` — 48 passed.

## Quickstart

```bash
python -m pytest                                          # contractcheck + demo tests
python -m contractcheck check demos/bounded_queue.py      # runtime-check the queue contract
python -m contractcheck check demos/token_bucket.py       # runtime-check the limiter contract
python -m contractcheck check demos/saturating_counter.py # runtime-check the counter contract
```

Python 3.11+, standard library only; pytest is the sole dev dependency. The Rattle projects need the Rattle toolchain (32 GiB RAM to build from source).

## Reading guide

- `projects/` — the Rattle projects, each with its own README stating its contract and honest status.
- `contractcheck/` — runtime contract checking in Rattle's style.
- `demos/` — each project's contract running today under contractcheck.

## Roadmap

1. Build Rattle when hardware allows (32 GiB RAM); machine-check every project and publish the verdicts, including the axioms each proof uses.
2. More projects in the same style: a ring log (oldest entries overwritten in order, reads never torn). The token bucket rate limiter and the saturating counter from this list are done: [token-bucket](projects/token-bucket/) and [saturating-counter](projects/saturating-counter/).
3. Contract exercises: small functions with one contract each, as a worked path from `requires`/`ensures` basics to frame properties.

The flagship verified-code projects live in [verity](https://github.com/usmanali-hub/verity); rattlelab is the wider Rattle projects collection.
