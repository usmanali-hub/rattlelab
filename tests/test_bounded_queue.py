"""Tests for the bounded-queue runtime mirror (demos/bounded_queue.py)."""

import sys
from collections import deque
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from bounded_queue import BoundedQueue, _pop_ok


def test_fifo_order_across_many_elements():
    queue = BoundedQueue(8)
    for value in range(8):
        assert queue.push(value * 3) is True
    assert [queue.pop() for _ in range(8)] == [v * 3 for v in range(8)]


def test_push_on_full_fails_and_changes_nothing():
    queue = BoundedQueue(3)
    for value in (1, 2, 3):
        queue.push(value)
    assert queue.push(4) is False
    assert queue.size() == 3
    assert [queue.pop(), queue.pop(), queue.pop()] == [1, 2, 3]


def test_pop_on_empty_returns_none_and_changes_nothing():
    queue = BoundedQueue(2)
    assert queue.pop() is None
    assert queue.pop() is None
    assert queue.size() == 0
    queue.push(7)
    assert queue.pop() == 7


def test_push_pop_roundtrip_on_empty():
    queue = BoundedQueue(5)
    queue.push(42)
    assert queue.pop() == 42
    assert queue.size() == 0


def test_peek_matches_pop_without_consuming():
    queue = BoundedQueue(3)
    assert queue.peek() is None
    queue.push(9)
    queue.push(8)
    assert queue.peek() == 9
    assert queue.pop() == 9
    assert queue.peek() == 8
    assert queue.size() == 1


def test_size_never_exceeds_capacity():
    queue = BoundedQueue(4)
    accepted = [queue.push(v) for v in range(20)]
    assert accepted == [True] * 4 + [False] * 16
    assert queue.size() == 4 == queue.capacity()


def test_wraparound_stress_matches_deque_oracle():
    queue = BoundedQueue(5)
    oracle = deque()
    next_value = 0
    for i in range(5000):
        if i % 4 == 3:
            expected = oracle.popleft() if oracle else None
            assert queue.pop() == expected
        else:
            accepted = queue.push(next_value)
            if len(oracle) < 5:
                assert accepted is True
                oracle.append(next_value)
            else:
                assert accepted is False
            next_value += 1
        assert queue.size() == len(oracle)
        assert queue.peek() == (oracle[0] if oracle else None)
    assert [queue.pop() for _ in range(len(oracle))] == list(oracle)


def test_capacity_must_be_positive():
    with pytest.raises(ValueError):
        BoundedQueue(0)


def test_requires_rejects_out_of_range_value():
    queue = BoundedQueue(2)
    with pytest.raises(ContractViolation):
        queue.push(-1)
    with pytest.raises(ContractViolation):
        queue.push(2**64)
    assert queue.size() == 0


class LifoQueue(BoundedQueue):
    """A deliberately broken queue: pop takes the newest element."""

    @ensures(lambda self, result, old: _pop_ok(self, result, old))
    def pop(self):
        if self._len == 0:
            return None
        slot = self._head + self._len - 1
        if slot >= self._capacity:
            slot -= self._capacity
        value = self._buf[slot]
        self._len -= 1
        return value


def test_lifo_pop_is_caught_by_fifo_clause():
    queue = LifoQueue(4)
    queue.push(1)
    queue.push(2)
    with pytest.raises(ContractViolation) as excinfo:
        queue.pop()
    assert excinfo.value.clause == "ensures"
    assert "pop" in excinfo.value.function


def test_bounded_queue_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "bounded_queue.py")
    assert passed, report
    assert report.count("PASS  example_") == 7
