"""Runtime mirror of projects/bounded-queue.

The Rattle project's contract: push on a full queue fails and
changes nothing, pop returns the oldest element, size never
exceeds capacity, push-then-pop on an empty queue returns the
pushed value, and pop on an empty queue fails and changes
nothing. This module states the same contract with contractcheck
decorators, in terms of the queue's FIFO model (the list of
elements in pop order), and checks it at run time on a real ring
buffer. Values are u64, as in the Rattle program. Runtime checking
covers the executions tried; the Rattle proof would cover all
inputs.

Run the checker:  python -m contractcheck check demos/bounded_queue.py
"""

import sys
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ensures, requires

U64_MAX = 2**64 - 1


def _model(queue):
    """The queue's elements in FIFO order — the contract's vocabulary."""
    return [
        queue._buf[(queue._head + i) % queue._capacity]
        for i in range(queue._len)
    ]


def _state(queue):
    return (list(queue._buf), queue._head, queue._len)


def _push_ok(queue, value, result, old):
    before = _model(old.self)
    after = _model(queue)
    if result is True:
        return after == before + [value] and len(after) <= queue._capacity
    return (
        result is False
        and after == before
        and len(before) == queue._capacity
        and _state(queue) == _state(old.self)
    )


def _pop_ok(queue, result, old):
    before = _model(old.self)
    after = _model(queue)
    if not before:
        return result is None and _state(queue) == _state(old.self)
    return result == before[0] and after == before[1:]


class BoundedQueue:
    def __init__(self, capacity):
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        self._buf = [0] * capacity
        self._head = 0
        self._len = 0
        self._capacity = capacity

    @requires(lambda self, value: 0 <= value <= U64_MAX)
    @ensures(lambda self, value, result, old: _push_ok(self, value, result, old))
    def push(self, value):
        if self._len == self._capacity:
            return False
        slot = self._head + self._len
        if slot >= self._capacity:
            slot -= self._capacity
        self._buf[slot] = value
        self._len += 1
        return True

    @ensures(lambda self, result, old: _pop_ok(self, result, old))
    def pop(self):
        if self._len == 0:
            return None
        value = self._buf[self._head]
        self._head += 1
        if self._head == self._capacity:
            self._head = 0
        self._len -= 1
        return value

    @ensures(
        lambda self, result, old: result == (_model(old.self)[0] if _model(old.self) else None)
        and _state(self) == _state(old.self)
    )
    def peek(self):
        if self._len == 0:
            return None
        return self._buf[self._head]

    def size(self):
        return self._len

    def capacity(self):
        return self._capacity


def example_fifo_order():
    queue = BoundedQueue(4)
    for value in (10, 20, 30):
        queue.push(value)
    return [queue.pop(), queue.pop(), queue.pop()] == [10, 20, 30]


def example_push_on_full_fails_and_changes_nothing():
    queue = BoundedQueue(3)
    for value in (1, 2, 3):
        queue.push(value)
    rejected = queue.push(4)
    return (
        rejected is False
        and queue.size() == 3
        and [queue.pop(), queue.pop(), queue.pop()] == [1, 2, 3]
    )


def example_pop_on_empty_fails_and_changes_nothing():
    queue = BoundedQueue(2)
    first = queue.pop()
    second = queue.pop()
    queue.push(7)
    return first is None and second is None and queue.pop() == 7


def example_push_pop_roundtrip_on_empty():
    queue = BoundedQueue(5)
    queue.push(42)
    return queue.pop() == 42 and queue.size() == 0 and queue.pop() is None


def example_peek_does_not_consume():
    queue = BoundedQueue(3)
    empty_peek = queue.peek()
    queue.push(9)
    queue.push(8)
    return (
        empty_peek is None
        and queue.peek() == 9
        and queue.peek() == 9
        and queue.pop() == 9
        and queue.peek() == 8
    )


def example_capacity_one_edge():
    queue = BoundedQueue(1)
    first = queue.push(5)
    rejected = queue.push(6)
    popped = queue.pop()
    refilled = queue.push(6)
    return (
        first is True
        and rejected is False
        and popped == 5
        and refilled is True
        and queue.pop() == 6
    )


def example_wraparound_cycles_match_deque_oracle():
    queue = BoundedQueue(4)
    oracle = deque()
    next_value = 0
    for i in range(2000):
        if i % 3 == 2:
            expected = oracle.popleft() if oracle else None
            if queue.pop() != expected:
                return False
        else:
            accepted = queue.push(next_value)
            if len(oracle) < 4:
                if accepted is not True:
                    return False
                oracle.append(next_value)
            elif accepted is not False:
                return False
            next_value += 1
        if queue.size() != len(oracle):
            return False
    return [queue.pop() for _ in range(len(oracle))] == list(oracle)
