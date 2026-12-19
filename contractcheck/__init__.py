"""contractcheck: runtime requires/ensures contracts for Python.

A small checker in Rattle's contract style, included so every
project in this repo can runtime-check its contracts today.
Runtime checking samples executions; it does not prove contracts
for all inputs, and nothing here claims otherwise.
"""

from .core import ContractViolation, ensures, requires

__all__ = ["ContractViolation", "ensures", "requires"]
