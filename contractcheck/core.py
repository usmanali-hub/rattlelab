"""Runtime contract checking in the style of Rattle's requires/ensures.

Rattle proves contracts for all inputs at build time. contractcheck
checks them at run time, on the executions that actually happen.
That is weaker than proof. What it shares with Rattle is the
contract style: a precondition the caller must establish
(``requires``), a postcondition the function guarantees
(``ensures``), and ``old`` values for talking about state before
the call.

Predicate convention: a predicate is a callable whose parameter
names match the wrapped function's parameter names. ``ensures``
predicates may also take ``result`` (the return value) and ``old``
(a deep-copied snapshot of the arguments from before the call;
``old.x`` or ``old("x")``). Only the names a predicate declares
are passed to it.
"""

from __future__ import annotations

import copy
import functools
import inspect


class ContractViolation(Exception):
    """A requires or ensures clause evaluated to False."""

    def __init__(self, function, clause, predicate_source, values):
        self.function = function
        self.clause = clause
        self.predicate_source = predicate_source
        self.values = values

        def render(value):
            if isinstance(value, dict):
                inner = ", ".join(
                    f"{k}={render(v)}" for k, v in value.items() if k != "self"
                )
                return "{" + inner + "}"
            text = repr(value)
            return text if len(text) <= 60 else f"<{type(value).__name__}>"

        rendered = ", ".join(
            f"{k}={render(v)}" for k, v in values.items() if k != "self"
        )
        super().__init__(
            f"contract violation in {function}: {clause} clause failed\n"
            f"  clause: {predicate_source}\n"
            f"  values: {rendered}"
        )


class _Old:
    """Snapshot of arguments before a call, for use in ensures clauses."""

    def __init__(self, snapshot):
        object.__setattr__(self, "_snapshot", snapshot)

    def __call__(self, name):
        return self._snapshot[name]

    def __getattr__(self, name):
        try:
            return self._snapshot[name]
        except KeyError:
            raise AttributeError(f"old has no argument named {name!r}") from None

    def __repr__(self):
        return f"old({self._snapshot!r})"


def _predicate_source(predicate):
    try:
        source = inspect.getsource(predicate)
    except (OSError, TypeError):
        return repr(predicate)
    start = source.find("lambda")
    if start == -1:
        return source.strip().splitlines()[0]
    snippet = source[start:]
    depth = 0
    for i, char in enumerate(snippet):
        if char in "([{":
            depth += 1
        elif char in ")]}":
            if depth == 0:
                snippet = snippet[:i]
                break
            depth -= 1
    return " ".join(snippet.split())


def _call_predicate(predicate, scope):
    params = inspect.signature(predicate).parameters
    kwargs = {name: scope[name] for name in params if name in scope}
    return predicate(**kwargs)


def _bind(func, args, kwargs):
    bound = inspect.signature(func).bind(*args, **kwargs)
    bound.apply_defaults()
    return dict(bound.arguments)


def _register(func, clause, predicate):
    contracts = getattr(func, "__contracts__", None)
    if contracts is None:
        contracts = []
        func.__contracts__ = contracts
    contracts.append((clause, _predicate_source(predicate)))
    return func


def requires(predicate):
    """Precondition: the caller must establish it; checked before the body."""

    def decorate(func):
        _register(func, "requires", predicate)

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            bound = _bind(func, args, kwargs)
            if not _call_predicate(predicate, bound):
                raise ContractViolation(
                    func.__qualname__, "requires", _predicate_source(predicate), bound
                )
            return func(*args, **kwargs)

        wrapper.__contracts__ = getattr(func, "__contracts__", [])
        return wrapper

    return decorate


def ensures(predicate):
    """Postcondition: checked after the body returns.

    The predicate may use the function's arguments (their values
    after the call), ``result``, and ``old`` (deep-copied argument
    values from before the call).
    """

    def decorate(func):
        _register(func, "ensures", predicate)

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            bound = _bind(func, args, kwargs)
            snapshot = copy.deepcopy(bound)
            result = func(*args, **kwargs)
            after = _bind(func, args, kwargs)
            scope = dict(after)
            scope["result"] = result
            scope["old"] = _Old(snapshot)
            if not _call_predicate(predicate, scope):
                values = dict(after)
                values["result"] = result
                values["old"] = snapshot
                raise ContractViolation(
                    func.__qualname__, "ensures", _predicate_source(predicate), values
                )
            return result

        wrapper.__contracts__ = getattr(func, "__contracts__", [])
        return wrapper

    return decorate
