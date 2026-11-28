"""The whitelisted formula AST.

Each node is an immutable, plain-data record — the spec's tuple-AST boundary,
not a Python ``ast`` node. Only these node types are executable. The parser
constructs them; the evaluator dispatches on the concrete type, so no attribute
lookup, subscript, import, string literal, or system call can be represented at
all.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class Number:
    value: Decimal
    position: int
    raw: str


@dataclass(frozen=True, slots=True)
class FieldRef:
    name: str
    position: int


@dataclass(frozen=True, slots=True)
class ParameterRef:
    name: str
    position: int


@dataclass(frozen=True, slots=True)
class UnaryOp:
    op: str
    operand: Expression
    position: int


@dataclass(frozen=True, slots=True)
class BinaryOp:
    op: str
    left: Expression
    right: Expression
    position: int


@dataclass(frozen=True, slots=True)
class Comparison:
    op: str
    left: Expression
    right: Expression
    position: int


@dataclass(frozen=True, slots=True)
class FunctionCall:
    name: str
    args: tuple[Expression, ...]
    position: int


type Expression = (
    Number | FieldRef | ParameterRef | UnaryOp | BinaryOp | Comparison | FunctionCall
)

COMPARISON_OPERATORS = frozenset({"=", "<>", "<", "<=", ">", ">="})
ARITHMETIC_OPERATORS = frozenset({"+", "-", "*", "/"})


def integer_literal_value(expression: Expression) -> int | None:
    """Return an integer literal's value, accepting a leading unary minus.

    ``ROUND``'s digit argument must be written as an integer constant; any
    other expression is rejected by the parser.
    """
    match expression:
        case Number(raw=raw, value=value) if "." not in raw:
            return int(value)
        case UnaryOp(op="-", operand=Number(raw=raw, value=value)) if "." not in raw:
            return -int(value)
        case UnaryOp(op="+", operand=Number(raw=raw, value=value)) if "." not in raw:
            return int(value)
        case _:
            return None
