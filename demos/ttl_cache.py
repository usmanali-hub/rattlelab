"""Runtime mirror of projects/ttl-cache.

The Rattle project's contract: capacity is fixed at
construction and the stored size never exceeds it; an entry
put at logical time `now` with time-to-live `ttl` expires at
`now + ttl` and is live exactly while `now < expiry`, so a get
at or after expiry misses and an expired entry is never
returned; overwriting a live key replaces its value and
refreshes its expiry from the overwrite time; a put first
purges every expired entry, and only if the cache is still
full evicts the least-recently-used live entry, returning the
evicted key (or None when nothing live was evicted); a get hit
returns the value and makes the entry most-recently-used
without changing its expiry; time is an integer logical clock
that only moves forward. This module states the same contract
with contractcheck decorators, in terms of the cache's model
(the stored (key, value, expiry) entries, least- to
most-recently-used), and checks it at run time. Keys and
values are u64, as in the Rattle program. One honest
difference: Python times are unbounded, while the Rattle
program's are u64, so its put and advance carry requires
clauses that `now + ttl` and `now + delta` do not overflow.
Runtime checking covers the executions tried; the Rattle proof
would cover all inputs.

Run the checker:  python -m contractcheck check demos/ttl_cache.py
"""

import sys
from collections import OrderedDict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ContractViolation, ensures, requires

U64_MAX = 2**64 - 1


def _model(cache):
    """The stored entries, least- to most-recently-used — the
    contract's vocabulary. Expired entries may still be stored
    (expiry is lazy); they are never returned, and the next put
    purges them before evicting anything live."""
    return [
        (key, value, expiry)
        for key, (value, expiry) in cache._entries.items()
    ]


def _live(model, now):
    """The live entries of a model at `now`: expiry still ahead.
    At `now == expiry` the entry is already expired."""
    return [entry for entry in model if now < entry[2]]


def _state(cache):
    return (_model(cache), cache._now, cache._capacity)


def _put_ok(cache, key, value, ttl, result, old):
    now = old.self._now
    # Expired entries go first, whatever their recency: only the
    # live entries compete for the slot.
    purged = _live(_model(old.self), now)
    entry = (key, value, now + ttl)
    if any(stored_key == key for stored_key, _, _ in purged):
        # Overwriting a live key: value and expiry are replaced,
        # the entry becomes most-recently-used, size is unchanged
        # by the overwrite itself, and nothing live is evicted.
        expected = [
            stored for stored in purged if stored[0] != key
        ] + [entry]
        evicted = None
    elif len(purged) == old.self._capacity:
        # Still full after the purge: the least-recently-used
        # live entry is the one that goes, and put says which.
        expected = purged[1:] + [entry]
        evicted = purged[0][0]
    else:
        expected = purged + [entry]
        evicted = None
    return (
        result == evicted
        and _model(cache) == expected
        and len(_model(cache)) <= cache._capacity
        # After a put nothing expired is left stored, and the
        # entry just put is live with the value just put.
        and _live(_model(cache), now) == _model(cache)
        and dict(
            (stored_key, stored_value)
            for stored_key, stored_value, _ in _model(cache)
        )[key]
        == value
        and cache._now == now
        and cache._capacity == old.self._capacity
    )


def _get_ok(cache, key, result, old):
    now = old.self._now
    before = _model(old.self)
    stored = [entry for entry in before if entry[0] == key]
    if stored and now < stored[0][2]:
        # A hit returns the value and refreshes recency only:
        # the entry moves to most-recently-used with its value
        # and expiry untouched.
        expected = [
            entry for entry in before if entry[0] != key
        ] + stored
        result_ok = result == stored[0][1]
    elif stored:
        # Expired: a miss, never the stored value, and the dead
        # entry is dropped so it stops occupying a slot.
        expected = [entry for entry in before if entry[0] != key]
        result_ok = result is None
    else:
        expected = before
        result_ok = result is None
    return (
        result_ok
        and _model(cache) == expected
        and len(_model(cache)) <= cache._capacity
        and cache._now == now
        and cache._capacity == old.self._capacity
    )


def _advance_ok(cache, delta, result, old):
    # The clock moves forward by exactly delta and nothing else
    # moves with it: expiry is lazy, so entries that the jump
    # carries past their expiry stay stored until a get or put
    # touches them — but no get will ever return them.
    return (
        result == old.self._now + delta
        and cache._now == old.self._now + delta
        and _model(cache) == _model(old.self)
        and cache._capacity == old.self._capacity
    )


def _live_entries_ok(cache, result, old):
    return (
        result == _live(_model(old.self), old.self._now)
        and len(result) <= cache._capacity
        and _state(cache) == _state(old.self)
    )


class TtlCache:
    """A capacity-bounded cache with per-entry expiry.

    capacity: fixed at construction, at least 1. Time is an
        integer logical clock starting at 0 and moved only by
        advance(); an entry put with time-to-live `ttl` at time
        `now` is live while `now < now_at_put + ttl`. When a put
        needs a slot it purges expired entries first, then
        evicts the least-recently-used live entry.
    """

    def __init__(self, capacity):
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        self._entries = OrderedDict()
        self._now = 0
        self._capacity = capacity

    @requires(
        lambda self, key, value, ttl: 0 <= key <= U64_MAX
        and 0 <= value <= U64_MAX
        and 1 <= ttl <= U64_MAX
    )
    @ensures(
        lambda self, key, value, ttl, result, old: _put_ok(
            self, key, value, ttl, result, old
        )
    )
    def put(self, key, value, ttl):
        """Store value under key, live for ttl ticks from now.
        Purges expired entries first; if the cache is still full
        and key is new, evicts the least-recently-used live entry
        and returns its key, else returns None. Overwriting a
        live key refreshes its value, expiry, and recency."""
        expired = [
            stored_key
            for stored_key, (_, expiry) in self._entries.items()
            if expiry <= self._now
        ]
        for stored_key in expired:
            del self._entries[stored_key]
        evicted = None
        if key not in self._entries and len(self._entries) == self._capacity:
            evicted, _ = self._entries.popitem(last=False)
        self._entries[key] = (value, self._now + ttl)
        self._entries.move_to_end(key)
        return evicted

    @requires(lambda self, key: 0 <= key <= U64_MAX)
    @ensures(
        lambda self, key, result, old: _get_ok(self, key, result, old)
    )
    def get(self, key):
        """The live value under key, or None if the key is absent
        or its entry has expired. A hit makes the entry
        most-recently-used; an expired entry is dropped. An
        expired value is never returned."""
        stored = self._entries.get(key)
        if stored is None:
            return None
        value, expiry = stored
        if expiry <= self._now:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return value

    @requires(lambda self, delta: 0 <= delta <= U64_MAX)
    @ensures(
        lambda self, delta, result, old: _advance_ok(
            self, delta, result, old
        )
    )
    def advance(self, delta):
        """Move the logical clock forward by delta ticks and
        return the new time. Time never goes backwards; entries
        the jump passes expire lazily, on next touch."""
        self._now += delta
        return self._now

    @ensures(
        lambda self, result, old: _live_entries_ok(self, result, old)
    )
    def live_entries(self):
        """Live (key, value, expiry) entries, least- to
        most-recently-used. Asking changes nothing."""
        return _live(_model(self), self._now)

    def __len__(self):
        """How many entries are live now. Expired entries still
        stored do not count."""
        return len(_live(_model(self), self._now))

    def capacity(self):
        return self._capacity

    def now(self):
        return self._now


def example_put_then_get_roundtrip():
    cache = TtlCache(3)
    evicted = cache.put(1, 100, 10)
    return (
        evicted is None
        and cache.get(1) == 100
        and cache.get(2) is None
        and len(cache) == 1
    )


def example_get_after_expiry_misses():
    cache = TtlCache(3)
    cache.put(1, 100, 5)
    cache.advance(4)
    # Live while now < expiry: at tick 4 the entry (expiry 5)
    # still answers; at tick 5 it is expired and misses.
    before = cache.get(1)
    cache.advance(1)
    return before == 100 and cache.get(1) is None and len(cache) == 0


def example_overwrite_refreshes_expiry_and_value():
    cache = TtlCache(2)
    cache.put(1, 100, 5)
    cache.advance(4)
    # Overwrite one tick before expiry: the new expiry is
    # 4 + 5 = 9, so the old expiry at 5 no longer applies.
    cache.put(1, 200, 5)
    cache.advance(4)
    still_live = cache.get(1)
    cache.advance(1)
    return still_live == 200 and cache.get(1) is None


def example_expired_entries_evicted_before_live_lru():
    cache = TtlCache(2)
    cache.put(1, 100, 1)
    cache.put(2, 200, 100)
    cache.advance(1)
    # Full on paper, but key 1 is expired: the put purges it and
    # the live least-recently-used entry (key 2) survives. No
    # live entry was evicted, so put returns None.
    evicted = cache.put(3, 300, 100)
    return (
        evicted is None
        and cache.get(1) is None
        and cache.get(2) == 200
        and cache.get(3) == 300
        and len(cache) == 2
    )


def example_lru_eviction_and_get_refreshes_recency():
    cache = TtlCache(2)
    cache.put(1, 100, 100)
    cache.put(2, 200, 100)
    # Touching key 1 makes key 2 the least-recently-used, so the
    # next put evicts key 2 — and says so.
    cache.get(1)
    evicted = cache.put(3, 300, 100)
    return (
        evicted == 2
        and cache.get(2) is None
        and cache.get(1) == 100
        and cache.get(3) == 300
    )


def example_size_never_exceeds_capacity():
    cache = TtlCache(3)
    evicted = [cache.put(key, key * 10, 100) for key in range(10)]
    # The first three puts fill the cache; each later put evicts
    # the then-least-recently-used key, in order.
    return (
        evicted == [None, None, None, 0, 1, 2, 3, 4, 5, 6]
        and len(cache) == 3
        and [key for key, _, _ in cache.live_entries()] == [7, 8, 9]
    )


def example_capacity_one_overwrite_evict_and_expire():
    cache = TtlCache(1)
    cache.put(1, 100, 5)
    overwritten = cache.put(1, 101, 5)
    evicted = cache.put(2, 200, 5)
    cache.advance(5)
    return (
        overwritten is None
        and evicted == 1
        and cache.get(1) is None
        and cache.get(2) is None
        and len(cache) == 0
    )


def example_out_of_range_inputs_rejected():
    cache = TtlCache(2)
    cache.put(1, 100, 10)
    for operation in (
        lambda: cache.put(-1, 100, 10),
        lambda: cache.put(2, 2**64, 10),
        lambda: cache.put(2, 200, 0),
        lambda: cache.get(-1),
        lambda: cache.advance(-1),
    ):
        try:
            operation()
        except ContractViolation:
            continue
        return False
    # Rejected calls changed nothing: time is still 0 and the
    # one live entry is still there.
    return cache.now() == 0 and cache.live_entries() == [(1, 100, 10)]
