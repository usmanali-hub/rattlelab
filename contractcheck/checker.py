"""Run a module's contract examples and report them like proof obligations.

A module opts in by defining functions named ``example_*``. Each
example exercises contracted code and returns True (or catches an
expected ContractViolation and returns True). The checker lists
every contract registered in the module, then one PASS/FAIL line
per example — what must hold, and whether the executions tried
actually held.
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path

from .core import ContractViolation


def load_module(path):
    path = Path(path)
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = module
    spec.loader.exec_module(module)
    return module


def list_contracts(module):
    """All (function name, clause, predicate source) registered in a module."""
    found = []
    for name, obj in sorted(vars(module).items()):
        contracts = getattr(obj, "__contracts__", None)
        if contracts:
            for clause, source in contracts:
                found.append((name, clause, source))
        if inspect.isclass(obj):
            for meth_name, meth in sorted(vars(obj).items()):
                contracts = getattr(meth, "__contracts__", None)
                if contracts:
                    for clause, source in contracts:
                        found.append((f"{name}.{meth_name}", clause, source))
    return found


def run_examples(module):
    """Run example_* functions. Returns list of (name, passed, detail)."""
    results = []
    for name, obj in sorted(vars(module).items()):
        if not name.startswith("example_") or not callable(obj):
            continue
        try:
            outcome = obj()
        except ContractViolation as exc:
            results.append((name, False, str(exc)))
        except Exception as exc:  # an example that crashes has failed
            results.append((name, False, f"{type(exc).__name__}: {exc}"))
        else:
            if outcome is False:
                results.append((name, False, "example returned False"))
            else:
                results.append((name, True, ""))
    return results


def check(path):
    """Check one module file. Returns (all_passed, report_text)."""
    module = load_module(path)
    contracts = list_contracts(module)
    results = run_examples(module)

    lines = [f"contractcheck check: {path}", ""]
    lines.append(f"Contracts registered ({len(contracts)}):")
    if contracts:
        for func_name, clause, source in contracts:
            lines.append(f"  {func_name}: {clause} {source}")
    else:
        lines.append("  (none)")
    lines.append("")
    lines.append(f"Contract examples ({len(results)}):")
    for name, passed, detail in results:
        lines.append(f"  {'PASS' if passed else 'FAIL'}  {name}")
        if not passed and detail:
            for detail_line in detail.splitlines():
                lines.append(f"        {detail_line}")
    lines.append("")
    failed = [name for name, passed, _ in results if not passed]
    if failed:
        lines.append(f"Verdict: FAIL — {len(failed)} of {len(results)} examples failed")
    else:
        lines.append(f"Verdict: PASS — {len(results)} of {len(results)} examples passed")
    lines.append(
        "Note: runtime checking covers the executions tried, not all inputs. "
        "This is not a proof."
    )
    return not failed, "\n".join(lines)
