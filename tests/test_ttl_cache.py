"""Tests for the ttl-cache runtime mirror (demos/ttl_cache.py)."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demos"))

from contractcheck import ContractViolation, ensures
from contractcheck.checker import check

from ttl_cache import TtlCache, _get_ok, _put_ok


class DictOracle:
    """Independent reference model: the contract over a plain dict.

    Each key maps to [value, expiry, recency], where recency is a
    strictly increasing counter stamped on every put and every
    get hit — no OrderedDict and no shared code with the demo.
    Live means now < expiry; a put purges expired entries first
    and only then evicts the live entry with the smallest
    recency stamp.
    """

    def __init__(self, capacity):
        self.capacity = capacity
        self.entries = {}
        self.now = 0
        self._stamp = 0

    def _next_stamp(self):
        self._stamp += 1
        return self._stamp

    def _live_keys(self):
        return [
            key
            for key, (_, expiry, _) in self.entries.items()
            if self.now < expiry
        ]

    def put(self, key, value, ttl):
        for stored_key in list(self.entries):
            if self.entries[stored_key][1] <= self.now:
                del self.entries[stored_key]
        evicted = None
        if key not in self.entries and len(self.entries) == self.capacity:
            evicted = min(
                self.entries, key=lambda stored: self.entries[stored][2]
            )
            del self.entries[evicted]
        self.entries[key] = [value, self.now + ttl, self._next_stamp()]
        return evicted

    def get(self, key):
        stored = self.entries.get(key)
        if stored is None:
            return None
        if stored[1] <= self.now:
            del self.entries[key]
            return None
        stored[2] = self._next_stamp()
        return stored[0]

    def advance(self, delta):
        self.now += delta
        return self.now

    def live_entries(self):
        live = [
            (key, value, expiry, stamp)
            for key, (value, expiry, stamp) in self.entries.items()
            if self.now < expiry
        ]
        live.sort(key=lambda entry: entry[3])
        return [(key, value, expiry) for key, value, expiry, _ in live]

    def __len__(self):
        return len(self._live_keys())


def test_put_then_get_returns_the_value():
    cache = TtlCache(3)
    assert cache.put(1, 100, 10) is None
    assert cache.get(1) == 100
    assert cache.get(2) is None
    assert len(cache) == 1
    assert cache.capacity() == 3


def test_entry_is_live_until_expiry_and_misses_at_expiry():
    cache = TtlCache(3)
    cache.put(1, 100, 5)
    cache.advance(4)
    # now = 4 < expiry 5: still live.
    assert cache.get(1) == 100
    cache.advance(1)
    # now = 5 == expiry: expired, and the value is never returned.
    assert cache.get(1) is None
    assert len(cache) == 0
    assert cache.live_entries() == []


def test_large_time_jump_expires_everything():
    cache = TtlCache(3)
    cache.put(1, 100, 5)
    cache.put(2, 200, 50)
    cache.advance(10**6)
    assert cache.get(1) is None
    assert cache.get(2) is None
    assert len(cache) == 0


def test_overwrite_refreshes_value_expiry_and_recency():
    cache = TtlCache(2)
    cache.put(1, 100, 5)
    cache.put(2, 200, 100)
    cache.advance(4)
    # Overwrite key 1 one tick before its expiry; the new expiry
    # is 4 + 5 = 9 and key 1 becomes most-recently-used.
    assert cache.put(1, 101, 5) is None
    assert [key for key, _, _ in cache.live_entries()] == [2, 1]
    cache.advance(4)
    assert cache.get(1) == 101
    cache.advance(1)
    assert cache.get(1) is None


def test_overwriting_an_expired_key_is_a_fresh_insert():
    cache = TtlCache(2)
    cache.put(1, 100, 1)
    cache.put(2, 200, 100)
    cache.advance(1)
    # Key 1 is expired, so re-putting it is a fresh insert after
    # the purge — key 2 is not evicted to make room for it.
    assert cache.put(1, 101, 100) is None
    assert cache.get(2) == 200
    assert cache.get(1) == 101
    assert len(cache) == 2


def test_expired_entries_purged_before_live_lru_eviction():
    cache = TtlCache(2)
    cache.put(1, 100, 1)
    cache.put(2, 200, 100)
    cache.advance(1)
    # The cache is full on paper but key 1 is dead: the put
    # purges it and live key 2, the LRU entry, survives.
    assert cache.put(3, 300, 100) is None
    assert cache.get(2) == 200
    assert cache.get(3) == 300
    assert cache.get(1) is None


def test_all_expired_purged_so_no_live_eviction():
    cache = TtlCache(2)
    cache.put(1, 100, 1)
    cache.put(2, 200, 2)
    cache.advance(5)
    assert cache.put(3, 300, 100) is None
    assert cache.put(4, 400, 100) is None
    assert len(cache) == 2
    assert [key for key, _, _ in cache.live_entries()] == [3, 4]


def test_lru_eviction_when_full_of_live_entries():
    cache = TtlCache(3)
    for key in (1, 2, 3):
        assert cache.put(key, key * 100, 100) is None
    # No get touched the order, so key 1 is least-recently-used.
    assert cache.put(4, 400, 100) == 1
    assert cache.get(1) is None
    assert [key for key, _, _ in cache.live_entries()] == [2, 3, 4]


def test_get_hit_refreshes_recency_but_not_expiry():
    cache = TtlCache(2)
    cache.put(1, 100, 5)
    cache.put(2, 200, 100)
    cache.advance(4)
    assert cache.get(1) == 100
    # The hit made key 1 most-recently-used, so key 2 is evicted
    # next — but key 1 still expires at tick 5.
    assert cache.put(3, 300, 100) == 2
    cache.advance(1)
    assert cache.get(1) is None
    assert cache.get(3) == 300


def test_get_miss_changes_nothing():
    cache = TtlCache(3)
    cache.put(1, 100, 100)
    cache.put(2, 200, 100)
    before = cache.live_entries()
    assert cache.get(99) is None
    assert cache.live_entries() == before
    # Recency is untouched too: key 1 is still the eviction victim.
    cache.put(3, 300, 100)
    assert cache.put(4, 400, 100) == 1


def test_size_never_exceeds_capacity_under_pressure():
    cache = TtlCache(4)
    for key in range(100):
        cache.put(key % 7, key, 3)
        assert len(cache) <= 4
        cache.advance(1)
        assert len(cache) <= 4


def test_capacity_one():
    cache = TtlCache(1)
    assert cache.put(1, 100, 5) is None
    assert cache.put(1, 101, 5) is None
    assert cache.put(2, 200, 5) == 1
    assert cache.get(1) is None
    assert cache.get(2) == 200
    cache.advance(5)
    assert cache.get(2) is None
    assert len(cache) == 0


def test_advance_zero_and_clock_only_moves_forward():
    cache = TtlCache(2)
    cache.put(1, 100, 10)
    assert cache.advance(0) == 0
    assert cache.advance(3) == 3
    assert cache.now() == 3
    assert cache.get(1) == 100


def test_capacity_must_be_positive():
    with pytest.raises(ValueError):
        TtlCache(0)
    with pytest.raises(ValueError):
        TtlCache(-2)


def test_out_of_range_inputs_rejected_and_change_nothing():
    cache = TtlCache(2)
    cache.put(1, 100, 10)
    with pytest.raises(ContractViolation):
        cache.put(-1, 100, 10)
    with pytest.raises(ContractViolation):
        cache.put(2, 2**64, 10)
    with pytest.raises(ContractViolation):
        cache.put(2, 200, 0)
    with pytest.raises(ContractViolation):
        cache.get(-1)
    with pytest.raises(ContractViolation):
        cache.advance(-1)
    assert cache.now() == 0
    assert cache.live_entries() == [(1, 100, 10)]


def test_property_random_sequences_match_dict_oracle():
    rng = random.Random(20261223)
    operations = 0
    for _trial in range(40):
        capacity = rng.choice([1, 2, 3, 4, 5])
        cache = TtlCache(capacity)
        oracle = DictOracle(capacity)
        for _ in range(250):
            operations += 1
            action = rng.random()
            if action < 0.45:
                # Small key pool against small capacities: constant
                # overwrites and capacity pressure.
                key = rng.randrange(0, 8)
                value = rng.randrange(0, 10**6)
                ttl = rng.randrange(1, 11)
                assert cache.put(key, value, ttl) == oracle.put(
                    key, value, ttl
                )
            elif action < 0.8:
                key = rng.randrange(0, 8)
                assert cache.get(key) == oracle.get(key)
            else:
                # Mostly small steps, sometimes a jump that expires
                # everything at once.
                delta = rng.choice([0, 1, 1, 2, 3, 5, 12, 100])
                assert cache.advance(delta) == oracle.advance(delta)
            assert cache.live_entries() == oracle.live_entries()
            assert len(cache) == len(oracle)
            assert len(cache) <= capacity
            assert cache.now() == oracle.now
        assert cache.live_entries() == oracle.live_entries()
    assert operations == 10_000


class ExpiredReturningCache(TtlCache):
    """A deliberately broken cache: get returns the stored value
    with no expiry check, so an expired entry answers as if it
    were still live. Recency handling is kept correct so the
    expiry clause is the one that has to catch it."""

    @ensures(lambda self, key, result, old: _get_ok(self, key, result, old))
    def get(self, key):
        stored = self._entries.get(key)
        if stored is None:
            return None
        self._entries.move_to_end(key)
        return stored[0]


def test_expired_returning_get_is_caught_by_get_clause():
    cache = ExpiredReturningCache(2)
    cache.put(1, 100, 5)
    cache.advance(5)
    # The entry expired at tick 5; the broken get returns 100
    # where the clause requires None.
    with pytest.raises(ContractViolation) as excinfo:
        cache.get(1)
    assert excinfo.value.clause == "ensures"
    assert "get" in excinfo.value.function


class WrongEvictionCache(TtlCache):
    """A deliberately broken cache: put purges expired entries
    correctly but evicts the most-recently-used live entry
    instead of the least-recently-used one."""

    @ensures(
        lambda self, key, value, ttl, result, old: _put_ok(
            self, key, value, ttl, result, old
        )
    )
    def put(self, key, value, ttl):
        expired = [
            stored_key
            for stored_key, (_, expiry) in self._entries.items()
            if expiry <= self._now
        ]
        for stored_key in expired:
            del self._entries[stored_key]
        evicted = None
        if key not in self._entries and len(self._entries) == self._capacity:
            evicted, _ = self._entries.popitem(last=True)
        self._entries[key] = (value, self._now + ttl)
        self._entries.move_to_end(key)
        return evicted


def test_wrong_eviction_is_caught_by_put_clause():
    cache = WrongEvictionCache(2)
    cache.put(1, 100, 100)
    cache.put(2, 200, 100)
    # Key 1 is least-recently-used and must be the victim; the
    # broken put evicts key 2 instead.
    with pytest.raises(ContractViolation) as excinfo:
        cache.put(3, 300, 100)
    assert excinfo.value.clause == "ensures"
    assert "put" in excinfo.value.function


def test_ttl_cache_demo_passes_checker():
    root = Path(__file__).resolve().parent.parent
    passed, report = check(root / "demos" / "ttl_cache.py")
    assert passed, report
    assert report.count("PASS  example_") == 8
