# bounded-queue

A fixed-capacity FIFO queue where the edge cases are proved, not tested.

## The contract, in plain English

- **Push on full fails cleanly:** pushing onto a full queue returns `false` and changes nothing — no element is dropped, overwritten, or moved.
- **Pop returns the oldest element:** elements come out in exactly the order they went in, however many times the ring buffer has wrapped around.
- **Size is bounded:** the size never exceeds the capacity, and the capacity never changes after construction.
- **Round-trip:** push a value onto an empty queue, pop immediately, and you get that value back with the queue empty again.
- **Pop on empty fails cleanly:** popping an empty queue returns `None` and changes nothing.
- **Peek is honest:** `peek` returns exactly what `pop` would return, without removing anything.

Contracts talk about the queue through its *model* — the list of elements in FIFO order — never about ring-buffer slots. The proof's job is to show the slots always realize the model.

## What the proof must show

- The ghost invariant (`well_formed`: capacity > 0, head names a real slot, count fits) discharges every index obligation and the no-overflow obligation on `head + len` — the latter needs one standard-library fact, that twice an allocated Vec's length fits in `usize`, and the proof file names it.
- `push`'s model equation — writing at the tail slot appends to the FIFO list — is the core lemma: an induction on the element count, in both the wrapped and unwrapped cases. Arithmetic tactics alone do not close it, and the proof file says so.
- `pop` is one unfold of the model definition: the head slot holds the model's first element, and advancing the head leaves exactly the model's tail.
- Failure atomicity (full push, empty pop) holds by construction: both returns precede any mutation.
- The round-trip wrapper composes `push`'s and `pop`'s clauses; it is two substitutions, not a search.

## Layout

- `src/lib.rt` — `Queue`, `new`, `push`, `pop`, `peek`, `size`, and the `push_pop_roundtrip` wrapper, with contracts. Ring buffer over a `Vec<u64>` allocated once at capacity.
- `specs/Lib.antt` — `model`, `seq`, `capacity`, `size`, `well_formed` vocabulary.
- `proofs/Lib.antt` — proof obligations per function and how each is discharged, including the one library fact relied on and the induction the model lemma needs.

## Status

Written and reviewed against the Rattle guide (https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Not yet machine-checked: building Rattle from source needs 32 GiB of memory and 4–6 hours on 12 cores, beyond the machine this was written on. Machine-checking is pending hardware.

The same contracts run today as runtime checks: `../../demos/bounded_queue.py` implements this queue under contractcheck, including wraparound cycles checked against a `collections.deque` oracle. Runtime checking covers the executions tried; proof covers all inputs. The demo is the bridge, not the destination.

## Run the runtime check today

```bash
python -m contractcheck check demos/bounded_queue.py
```
