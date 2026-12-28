"""Runtime mirror of projects/lease-manager.

The Rattle project's contract: leases on named resources,
held by named holders, on an integer logical clock that only
moves forward. ``acquire(resource, holder, ttl)`` takes the
lease if no live lease exists on the resource and returns a
fencing generation -- a strictly increasing token, never
reused -- or returns None and changes nothing. A lease taken
at time ``now`` with time-to-live ``ttl`` expires at
``now + ttl`` and is live exactly while ``now < expiry``.
``renew`` and ``release`` succeed only for the current holder
presenting the current generation before expiry; a stale
holder whose lease expired and was taken by someone else
cannot renew over, or release, the successor's lease. Seven
clauses state the contract:

1. Clock and expiry: time starts at 0 and moves only by
   advance(delta), delta >= 0, by exactly delta. A lease
   acquired or renewed at ``now`` with ``ttl`` expires at
   ``now + ttl`` and is live exactly while ``now < expiry``;
   at the expiry tick it is already dead.
2. Exclusivity: acquire succeeds exactly when the resource
   has no live lease (absent, expired, or released). Success
   records the holder, expiry ``now + ttl``, and a fresh
   generation greater than every generation issued before,
   and returns that generation. Failure -- a live lease held
   by anyone, including the caller -- returns None and
   changes nothing, generation counter included.
3. Expiry frees: once the clock reaches the expiry tick, the
   resource is acquirable by anyone, the old holder keeps no
   rights, and holder() reports None. Expiry is lazy in
   storage and exact in observation: a dead lease is never
   reported live and never blocks an acquire.
4. Renew only by the current holder, before expiry: renew
   succeeds exactly when a live lease on the resource is
   held by the caller with the presented generation; success
   sets the expiry to ``now + ttl`` (from the renew time,
   even if that is sooner than the old expiry -- renew
   restates the lease, it does not promise extension) with
   holder and generation unchanged. A non-holder, a wrong or
   stale generation, an expired lease, or no lease returns
   False and changes nothing. Renewing after expiry is not a
   resurrection: the caller must acquire again and take a
   new generation.
5. Release only by the current holder: release succeeds
   exactly when a live lease is held by the caller with the
   presented generation; success removes it and the resource
   is immediately acquirable. A stale holder -- lease expired
   and since taken by a successor, even a successor with the
   same holder id but a newer generation -- cannot release
   the successor's lease; neither can a non-holder, a wrong
   generation, or a release after expiry. Failure returns
   False and changes nothing.
6. Queries report exactly and mutate nothing: holder(resource)
   is the live holder or None; snapshot() is exactly the live
   leases as (resource, holder, generation, expiry) sorted by
   resource; now() is the clock. Asking changes nothing --
   in particular, asking does not purge, renew, or free.
7. Accounting: generations are issued in strictly increasing
   order, one per successful acquire, never reused across
   release, expiry, or reacquisition, so a generation names
   one lease for all time. At most one lease is stored per
   resource. Every failed operation changes nothing at all,
   clock and generation counter included. Resource, holder,
   and generation are u64 and ttl >= 1; bad arguments raise
   and change nothing, and advance backwards is a contract
   violation, not a clamp.

This module states the same contract with contractcheck
decorators, in terms of the manager's model -- (now,
next_generation, stored leases) -- and checks it at run time.
One honest difference: Python integers are unbounded, while
the Rattle program's are u64, so its acquire, renew, and
advance carry requires clauses that ``now + ttl``,
``now + delta``, and the next generation do not overflow;
here those overflows raise OverflowError and change nothing.
Runtime checking covers the executions tried; the Rattle proof
would cover all inputs.

Run the checker:  python -m contractcheck check demos/lease_manager.py
"""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contractcheck import ContractViolation, ensures, requires

U64_MAX = 2**64 - 1


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_u64(value):
    return _is_int(value) and 0 <= value <= U64_MAX


def _model(manager):
    """The manager's model -- the contract's vocabulary:
    (now, next_generation, stored leases), where stored leases
    is a tuple of (resource, holder, generation, expiry)
    sorted by resource. Expired leases may still be stored
    (expiry is lazy); they are never live, never reported,
    and never block an acquire."""
    return (
        manager._now,
        manager._next_generation,
        tuple(
            (resource, holder, generation, expiry)
            for resource, (holder, generation, expiry) in sorted(
                manager._leases.items()
            )
        ),
    )


def _live(model):
    """The live leases of a model: expiry still ahead of the
    clock. At ``now == expiry`` the lease is already dead."""
    now, _next_generation, leases = model
    return tuple(lease for lease in leases if now < lease[3])


def _well_formed(model):
    """The invariant every state must satisfy: the clock and
    generation counter are in range, resources are distinct
    (at most one stored lease each), generations are distinct
    and below the counter (issued once, never reused), and
    every expiry is a valid tick."""
    now, next_generation, leases = model
    resources = [lease[0] for lease in leases]
    generations = [lease[2] for lease in leases]
    return (
        0 <= now <= U64_MAX
        and 1 <= next_generation <= U64_MAX + 1
        and len(set(resources)) == len(resources)
        and len(set(generations)) == len(generations)
        and all(
            _valid_u64(resource)
            and _valid_u64(holder)
            and 1 <= generation < next_generation
            and 1 <= expiry <= U64_MAX
            for resource, holder, generation, expiry in leases
        )
    )


def _stored(model, resource):
    for lease in model[2]:
        if lease[0] == resource:
            return lease
    return None


def _acquire_ok(manager, resource, holder, ttl, result, old):
    old_model = _model(old.self)
    now, next_generation, leases = old_model
    current = _stored(old_model, resource)
    if current is not None and now < current[3]:
        # A live lease -- anyone's, including the caller's --
        # blocks the acquire, and the failure changes nothing,
        # generation counter included (clause 2).
        expected_model, expected_result = old_model, None
    else:
        # Absent, expired, or released: the acquire lands with
        # a fresh generation, replacing any dead stored lease
        # on the resource (clauses 2-3).
        kept = tuple(
            lease for lease in leases if lease[0] != resource
        )
        placed = tuple(
            sorted(
                kept
                + (
                    (
                        resource,
                        holder,
                        next_generation,
                        now + ttl,
                    ),
                )
            )
        )
        expected_model = (now, next_generation + 1, placed)
        expected_result = next_generation
    return (
        result == expected_result
        and _model(manager) == expected_model
        and _well_formed(_model(manager))
    )


def _renew_ok(manager, resource, holder, generation, ttl, result, old):
    old_model = _model(old.self)
    now, next_generation, leases = old_model
    current = _stored(old_model, resource)
    if (
        current is not None
        and now < current[3]
        and current[1] == holder
        and current[2] == generation
    ):
        # The current holder, before expiry, with the current
        # generation: expiry restated from now, holder and
        # generation unchanged (clause 4).
        placed = tuple(
            (r, h, g, now + ttl) if r == resource else (r, h, g, e)
            for r, h, g, e in leases
        )
        expected_model, expected_result = (
            (now, next_generation, placed),
            True,
        )
    else:
        # Non-holder, stale or wrong generation, expired, or
        # absent: no resurrection, nothing changes (clause 4).
        expected_model, expected_result = old_model, False
    return (
        result is expected_result
        and _model(manager) == expected_model
        and _well_formed(_model(manager))
    )


def _release_ok(manager, resource, holder, generation, result, old):
    old_model = _model(old.self)
    now, next_generation, leases = old_model
    current = _stored(old_model, resource)
    if (
        current is not None
        and now < current[3]
        and current[1] == holder
        and current[2] == generation
    ):
        placed = tuple(
            lease for lease in leases if lease[0] != resource
        )
        expected_model, expected_result = (
            (now, next_generation, placed),
            True,
        )
    else:
        # A stale holder cannot release a successor's lease;
        # neither can a non-holder or a release after expiry.
        # Nothing changes (clause 5).
        expected_model, expected_result = old_model, False
    return (
        result is expected_result
        and _model(manager) == expected_model
        and _well_formed(_model(manager))
    )


def _advance_ok(manager, delta, result, old):
    old_model = _model(old.self)
    # The clock moves forward by exactly delta and nothing
    # else moves with it: expiry is lazy, so leases the jump
    # carries past their expiry stay stored until an acquire
    # replaces them -- but they are dead from the expiry tick
    # and no query reports them (clauses 1 and 3).
    return (
        result == old_model[0] + delta
        and _model(manager)
        == (old_model[0] + delta, old_model[1], old_model[2])
        and _well_formed(_model(manager))
    )


def _holder_ok(manager, resource, result, old):
    old_model = _model(old.self)
    current = _stored(old_model, resource)
    expected = (
        current[1]
        if current is not None and old_model[0] < current[3]
        else None
    )
    return result == expected and _model(manager) == old_model


def _snapshot_ok(manager, result, old):
    old_model = _model(old.self)
    return (
        result == list(_live(old_model))
        and _model(manager) == old_model
    )


def _check_id(name, value):
    if not _valid_u64(value):
        raise ValueError(f"{name} must be a u64 integer, got {value!r}")


def _check_ttl(ttl):
    if not _is_int(ttl) or not 1 <= ttl <= U64_MAX:
        raise ValueError(f"ttl must be an integer >= 1, got {ttl!r}")


class LeaseManager:
    """Leases on named resources with fencing generations.

    Time is an integer logical clock starting at 0, moved only
    by advance(). acquire(resource, holder, ttl) returns the
    lease's generation, or None if a live lease blocks it.
    renew(resource, holder, generation, ttl) and
    release(resource, holder, generation) succeed only for
    the current holder with the current generation before
    expiry. holder(resource) and snapshot() report live
    leases only and change nothing.
    """

    def __init__(self):
        self._now = 0
        # Next fencing generation to issue. Generations start
        # at 1 and are never reused.
        self._next_generation = 1
        # resource -> (holder, generation, expiry). Expired
        # entries stay until an acquire replaces them.
        self._leases = {}

    @ensures(
        lambda self, resource, holder, ttl, result, old: _acquire_ok(
            self, resource, holder, ttl, result, old
        )
    )
    def acquire(self, resource, holder, ttl):
        """Take the lease on resource for ttl ticks. Returns
        the fencing generation, or None -- changing nothing --
        if a live lease blocks it."""
        _check_id("resource", resource)
        _check_id("holder", holder)
        _check_ttl(ttl)
        current = self._leases.get(resource)
        if current is not None and self._now < current[2]:
            return None
        if self._next_generation > U64_MAX:
            raise OverflowError(
                "generation space exhausted: no fencing token "
                "left to issue"
            )
        if self._now + ttl > U64_MAX:
            raise OverflowError(
                "expiry would overflow the u64 logical clock"
            )
        generation = self._next_generation
        self._next_generation += 1
        self._leases[resource] = (
            holder,
            generation,
            self._now + ttl,
        )
        return generation

    @ensures(
        lambda self, resource, holder, generation, ttl, result, old: _renew_ok(
            self, resource, holder, generation, ttl, result, old
        )
    )
    def renew(self, resource, holder, generation, ttl):
        """Restate a live lease's expiry to now + ttl. True
        only for the current holder with the current
        generation before expiry; False, changing nothing,
        otherwise -- including after expiry."""
        _check_id("resource", resource)
        _check_id("holder", holder)
        _check_id("generation", generation)
        _check_ttl(ttl)
        current = self._leases.get(resource)
        if (
            current is None
            or self._now >= current[2]
            or current[0] != holder
            or current[1] != generation
        ):
            return False
        if self._now + ttl > U64_MAX:
            raise OverflowError(
                "expiry would overflow the u64 logical clock"
            )
        self._leases[resource] = (holder, generation, self._now + ttl)
        return True

    @ensures(
        lambda self, resource, holder, generation, result, old: _release_ok(
            self, resource, holder, generation, result, old
        )
    )
    def release(self, resource, holder, generation):
        """Give up a live lease. True only for the current
        holder with the current generation before expiry; a
        stale holder cannot release a successor's lease."""
        _check_id("resource", resource)
        _check_id("holder", holder)
        _check_id("generation", generation)
        current = self._leases.get(resource)
        if (
            current is None
            or self._now >= current[2]
            or current[0] != holder
            or current[1] != generation
        ):
            return False
        del self._leases[resource]
        return True

    @requires(lambda self, delta: _is_int(delta) and 0 <= delta <= U64_MAX)
    @ensures(
        lambda self, delta, result, old: _advance_ok(
            self, delta, result, old
        )
    )
    def advance(self, delta):
        """Move the logical clock forward by delta ticks and
        return the new time. Time never goes backwards."""
        if self._now + delta > U64_MAX:
            raise OverflowError(
                "advance would overflow the u64 logical clock"
            )
        self._now += delta
        return self._now

    @ensures(
        lambda self, resource, result, old: _holder_ok(
            self, resource, result, old
        )
    )
    def holder(self, resource):
        """The live holder of resource, or None. Pure."""
        _check_id("resource", resource)
        current = self._leases.get(resource)
        if current is None or self._now >= current[2]:
            return None
        return current[0]

    @ensures(
        lambda self, result, old: _snapshot_ok(self, result, old)
    )
    def snapshot(self):
        """Live leases as (resource, holder, generation,
        expiry), sorted by resource. Pure."""
        return [
            (resource, holder, generation, expiry)
            for resource, (holder, generation, expiry) in sorted(
                self._leases.items()
            )
            if self._now < expiry
        ]

    def now(self):
        return self._now


def example_acquire_is_exclusive_until_release():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    if generation != 1 or manager.holder(10) != 100:
        return False
    # A live lease blocks everyone, including its own holder
    # acquiring again, and the failures change nothing.
    if manager.acquire(10, 200, 5) is not None:
        return False
    if manager.acquire(10, 100, 5) is not None:
        return False
    if manager.snapshot() != [(10, 100, 1, 5)]:
        return False
    # A different resource is independent.
    if manager.acquire(11, 200, 5) != 2:
        return False
    # Release frees the resource at once, and the next
    # acquire takes a fresh, larger generation.
    if manager.release(10, 100, generation) is not True:
        return False
    return (
        manager.holder(10) is None
        and manager.acquire(10, 200, 5) == 3
        and manager.snapshot() == [(10, 200, 3, 5), (11, 200, 2, 5)]
    )


def example_expiry_frees_at_the_expiry_tick():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    manager.advance(4)
    # One tick before expiry the lease is still live and
    # still blocks.
    if manager.holder(10) != 100:
        return False
    if manager.acquire(10, 200, 5) is not None:
        return False
    manager.advance(1)
    # At the expiry tick the lease is dead: no holder, no
    # snapshot entry, and anyone may acquire.
    if manager.now() != 5 or manager.holder(10) is not None:
        return False
    if manager.snapshot() != []:
        return False
    successor = manager.acquire(10, 200, 5)
    return (
        successor is not None
        and successor > generation
        and manager.snapshot() == [(10, 200, successor, 10)]
    )


def example_renew_before_expiry_restates_expiry():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    manager.advance(4)
    # Renewed at t=4 with ttl 5: expiry moves to t=9, holder
    # and generation unchanged.
    if manager.renew(10, 100, generation, 5) is not True:
        return False
    if manager.snapshot() != [(10, 100, generation, 9)]:
        return False
    manager.advance(4)
    if manager.holder(10) != 100:
        return False
    manager.advance(1)
    return manager.now() == 9 and manager.holder(10) is None


def example_renew_after_expiry_is_not_resurrection():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    manager.advance(5)
    # At expiry the old holder cannot renew the dead lease
    # back to life, and the failed renew changes nothing.
    if manager.renew(10, 100, generation, 5) is not False:
        return False
    if manager.holder(10) is not None or manager.snapshot() != []:
        return False
    # The way back is a fresh acquire with a new generation.
    fresh = manager.acquire(10, 100, 5)
    return fresh is not None and fresh > generation


def example_stale_holder_cannot_release_or_renew_successor():
    manager = LeaseManager()
    stale = manager.acquire(10, 100, 5)
    manager.advance(5)
    successor = manager.acquire(10, 200, 5)
    if successor is None or successor <= stale:
        return False
    # The stale holder's release and renew both fail and the
    # successor's lease is untouched.
    if manager.release(10, 100, stale) is not False:
        return False
    if manager.renew(10, 100, stale, 99) is not False:
        return False
    if manager.snapshot() != [(10, 200, successor, 10)]:
        return False
    # Even the successor's holder id with the stale
    # generation has no rights: the generation is the proof.
    if manager.release(10, 200, stale) is not False:
        return False
    return manager.release(10, 200, successor) is True


def example_only_current_holder_and_generation_may_act():
    manager = LeaseManager()
    generation = manager.acquire(10, 100, 5)
    # Non-holder, wrong generation, and absent resource all
    # fail and change nothing.
    for result in (
        manager.renew(10, 200, generation, 5),
        manager.renew(10, 100, generation + 1, 5),
        manager.release(10, 200, generation),
        manager.release(10, 100, generation + 1),
        manager.renew(99, 100, generation, 5),
        manager.release(99, 100, generation),
    ):
        if result is not False:
            return False
    if manager.snapshot() != [(10, 100, generation, 5)]:
        return False
    return manager.release(10, 100, generation) is True


def example_queries_report_live_only_and_change_nothing():
    manager = LeaseManager()
    manager.acquire(20, 200, 3)
    manager.acquire(10, 100, 9)
    manager.advance(3)
    # Resource 20's lease died at t=3; snapshot is live leases
    # only, sorted by resource, and asking changes nothing.
    if manager.snapshot() != [(10, 100, 2, 9)]:
        return False
    if manager.holder(20) is not None or manager.holder(10) != 100:
        return False
    if manager.snapshot() != [(10, 100, 2, 9)] or manager.now() != 3:
        return False
    # The dead lease did not block, and its generation is not
    # reused.
    return manager.acquire(20, 300, 3) == 3


def example_random_operations_match_oracle():
    manager = LeaseManager()
    # Independent oracle: a plain dict of resource ->
    # [holder, generation, expiry] plus the clock and the
    # generation counter, written from the plain-English
    # clauses. No shared code with the implementation.
    oracle = {"now": 0, "next_generation": 1, "leases": {}}

    def oracle_live(resource):
        lease = oracle["leases"].get(resource)
        if lease is None or oracle["now"] >= lease[2]:
            return None
        return lease

    rng = random.Random(20261228)
    for _ in range(2_000):
        resource = rng.randrange(0, 4)
        holder = rng.randrange(0, 4)
        ttl = rng.randrange(1, 6)
        generation = rng.randrange(1, oracle["next_generation"] + 2)
        roll = rng.random()
        if roll < 0.35:
            expected = (
                None
                if oracle_live(resource) is not None
                else oracle["next_generation"]
            )
            if manager.acquire(resource, holder, ttl) != expected:
                return False
            if expected is not None:
                oracle["leases"][resource] = [
                    holder,
                    expected,
                    oracle["now"] + ttl,
                ]
                oracle["next_generation"] += 1
        elif roll < 0.55:
            lease = oracle_live(resource)
            expected = (
                lease is not None
                and lease[0] == holder
                and lease[1] == generation
            )
            result = manager.renew(resource, holder, generation, ttl)
            if result is not expected:
                return False
            if expected:
                lease[2] = oracle["now"] + ttl
        elif roll < 0.70:
            lease = oracle_live(resource)
            expected = (
                lease is not None
                and lease[0] == holder
                and lease[1] == generation
            )
            if manager.release(resource, holder, generation) is not expected:
                return False
            if expected:
                del oracle["leases"][resource]
        elif roll < 0.85:
            delta = rng.randrange(0, 4)
            oracle["now"] += delta
            if manager.advance(delta) != oracle["now"]:
                return False
        else:
            lease = oracle_live(resource)
            expected = lease[0] if lease is not None else None
            if manager.holder(resource) != expected:
                return False
        expected_snapshot = [
            (r, lease[0], lease[1], lease[2])
            for r, lease in sorted(oracle["leases"].items())
            if oracle["now"] < lease[2]
        ]
        if manager.snapshot() != expected_snapshot:
            return False
        if manager.now() != oracle["now"]:
            return False
    return True
