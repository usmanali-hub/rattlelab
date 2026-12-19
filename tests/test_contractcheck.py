"""Tests for the contractcheck runtime contract checker."""

from pathlib import Path

import pytest

from contractcheck import ContractViolation, ensures, requires
from contractcheck.checker import check
from contractcheck.cli import main


@requires(lambda x: x > 0)
@ensures(lambda x, result: result == x * 2)
def double_positive(x):
    return x * 2


def test_requires_and_ensures_pass():
    assert double_positive(21) == 42


def test_requires_violation_names_function_clause_and_values():
    with pytest.raises(ContractViolation) as excinfo:
        double_positive(-3)
    violation = excinfo.value
    assert violation.clause == "requires"
    assert "double_positive" in violation.function
    assert violation.values["x"] == -3


@ensures(lambda x, result: result > x)
def broken_increment(x):
    return x - 1


def test_ensures_violation_is_caught():
    with pytest.raises(ContractViolation) as excinfo:
        broken_increment(10)
    assert excinfo.value.clause == "ensures"
    assert excinfo.value.values["result"] == 9


class Counter:
    def __init__(self):
        self.value = 0

    @ensures(lambda self, amount, old: self.value == old.self.value + amount)
    def add(self, amount):
        self.value += amount


def test_old_captures_state_before_the_call():
    counter = Counter()
    counter.add(5)
    counter.add(7)
    assert counter.value == 12


PASSING_MODULE = '''
import sys
from pathlib import Path
sys.path.insert(0, {root!r})
from contractcheck import ensures, requires

@requires(lambda x: x > 0)
@ensures(lambda x, result: result == x + 1)
def increment(x):
    return x + 1

def example_increment_works():
    return increment(41) == 42
'''

FAILING_MODULE = '''
import sys
from pathlib import Path
sys.path.insert(0, {root!r})
from contractcheck import ensures

@ensures(lambda x, result: result == x + 1)
def increment(x):
    return x + 2

def example_increment_works():
    return increment(41) == 42
'''


def _write(tmp_path, name, template):
    root = str(Path(__file__).resolve().parent.parent)
    path = tmp_path / name
    path.write_text(template.format(root=root))
    return path


def test_checker_passes_a_good_module(tmp_path):
    path = _write(tmp_path, "good_mod.py", PASSING_MODULE)
    passed, report = check(path)
    assert passed
    assert "PASS  example_increment_works" in report
    assert "increment: requires" in report
    assert "Verdict: PASS" in report


def test_checker_fails_a_broken_module_with_detail(tmp_path):
    path = _write(tmp_path, "bad_mod.py", FAILING_MODULE)
    passed, report = check(path)
    assert not passed
    assert "FAIL  example_increment_works" in report
    assert "ensures clause failed" in report
    assert "Verdict: FAIL" in report


def test_cli_exit_codes(tmp_path, capsys):
    good = _write(tmp_path, "good_cli.py", PASSING_MODULE)
    bad = _write(tmp_path, "bad_cli.py", FAILING_MODULE)
    assert main(["check", str(good)]) == 0
    assert main(["check", str(bad)]) == 1
    capsys.readouterr()
