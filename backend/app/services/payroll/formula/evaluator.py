"""Decimal evaluator for the whitelisted formula AST.

All arithmetic runs in a Decimal context with precision 28 and exponents
limited to 100. The evaluator performs no implicit rounding; callers apply
field-level scale checks. Evaluation spends from a step budget so hostile or
accidental formulas cannot exhaust the server.
"""

from collections.abc import Mapping
from decimal import (
    ROUND_HALF_UP,
    Decimal,
    DecimalException,
    InvalidOperation,
    Overflow,
    Subnormal,
    Underflow,
    localcontext,
)

from app.services.payroll.errors import FormulaErrorCode
from app.services.payroll.formula.ast import (
    BinaryOp,
    Comparison,
    Expression,
    FieldRef,
    FunctionCall,
    Number,
    ParameterRef,
    UnaryOp,
    integer_literal_value,
)
from app.services.payroll.formula.catalog import (
    DECIMAL_EXPONENT_LIMIT,
    DECIMAL_PRECISION,
    MAX_EVALUATION_STEPS,
)
from app.services.payroll.formula.errors import FormulaError


class _Budget:
    def __init__(self, steps: int, *, field_key: str) -> None:
        self._remaining = steps
        self._field_key = field_key

    def spend(self, position: int | None) -> None:
        if self._remaining <= 0:
            raise FormulaError(
                FormulaErrorCode.LIMIT_EXCEEDED,
                field_key=self._field_key,
                position=position,
                message=f"公式求值不能超过 {MAX_EVALUATION_STEPS} 步",
            )
        self._remaining -= 1


def evaluate(
    expression: Expression,
    *,
    values: Mapping[str, Decimal],
    params: Mapping[str, Decimal],
    field_key: str,
    step_limit: int = MAX_EVALUATION_STEPS,
) -> Decimal:
    """Evaluate one compiled expression for one field."""
    budget = _Budget(step_limit, field_key=field_key)
    with localcontext() as context:
        context.prec = DECIMAL_PRECISION
        context.Emax = DECIMAL_EXPONENT_LIMIT
        context.Emin = -DECIMAL_EXPONENT_LIMIT
        # Values below Emin are out of range, not silently zero.
        context.traps[Underflow] = True
        context.traps[Subnormal] = True
        try:
            result = _eval(expression, values, params, field_key, budget)
        except FormulaError:
            raise
        except Overflow:
            raise _range_error(field_key, expression)
        except InvalidOperation:
            raise _range_error(field_key, expression)
        except DecimalException:
            raise _range_error(field_key, expression)
    if not result.is_finite() or _outside_exponent_range(result):
        raise _range_error(field_key, expression)
    return result


def _outside_exponent_range(value: Decimal) -> bool:
    if value.is_zero():
        return False
    return abs(value.adjusted()) > DECIMAL_EXPONENT_LIMIT


def _range_error(field_key: str, expression: Expression) -> FormulaError:
    return FormulaError(
        FormulaErrorCode.VALUE_RANGE,
        field_key=field_key,
        position=expression.position,
    )


def _eval(
    expression: Expression,
    values: Mapping[str, Decimal],
    params: Mapping[str, Decimal],
    field_key: str,
    budget: _Budget,
) -> Decimal:
    budget.spend(getattr(expression, "position", None))

    match expression:
        case Number(value=value):
            return value
        case FieldRef(name=name, position=position):
            return _lookup(values, name, position, field_key, "字段")
        case ParameterRef(name=name, position=position):
            return _lookup(params, name, position, field_key, "参数")
        case UnaryOp(op=op, operand=operand):
            value = _eval(operand, values, params, field_key, budget)
            return value if op == "+" else -value
        case BinaryOp(op=op, left=left, right=right, position=position):
            left_value = _eval(left, values, params, field_key, budget)
            right_value = _eval(right, values, params, field_key, budget)
            return _apply_binary(op, left_value, right_value, position, field_key)
        case Comparison(op=op, left=left, right=right):
            left_value = _eval(left, values, params, field_key, budget)
            right_value = _eval(right, values, params, field_key, budget)
            return Decimal(1) if _compare(op, left_value, right_value) else Decimal(0)
        case FunctionCall(name=name, args=args, position=position):
            return _call_function(
                name, args, position, values, params, field_key, budget
            )
        case _:
            raise FormulaError(
                FormulaErrorCode.TYPE_ERROR,
                field_key=field_key,
                message="公式包含不允许的节点",
            )


def _lookup(
    scope: Mapping[str, Decimal],
    name: str,
    position: int,
    field_key: str,
    kind: str,
) -> Decimal:
    value = scope.get(name)
    if value is None:
        raise FormulaError(
            FormulaErrorCode.MISSING_VALUE,
            field_key=field_key,
            position=position,
            message=f"公式引用的{kind} {name} 缺少值",
            params={"reference": name},
        )
    return value


def _apply_binary(
    operator: str, left: Decimal, right: Decimal, position: int, field_key: str
) -> Decimal:
    match operator:
        case "+":
            return left + right
        case "-":
            return left - right
        case "*":
            return left * right
        case "/":
            if right.is_zero():
                raise FormulaError(
                    FormulaErrorCode.DIVISION_BY_ZERO,
                    field_key=field_key,
                    position=position,
                )
            return left / right
        case _:
            raise FormulaError(
                FormulaErrorCode.TYPE_ERROR,
                field_key=field_key,
                position=position,
            )


def _compare(operator: str, left: Decimal, right: Decimal) -> bool:
    match operator:
        case "=":
            return left == right
        case "<>":
            return left != right
        case "<":
            return left < right
        case "<=":
            return left <= right
        case ">":
            return left > right
        case ">=":
            return left >= right
        case _:
            return False


def _call_function(
    name: str,
    args: tuple[Expression, ...],
    position: int,
    values: Mapping[str, Decimal],
    params: Mapping[str, Decimal],
    field_key: str,
    budget: _Budget,
) -> Decimal:
    if name == "if":
        condition = _eval(args[0], values, params, field_key, budget)
        branch = args[1] if condition != 0 else args[2]
        return _eval(branch, values, params, field_key, budget)
    if name == "round":
        value = _eval(args[0], values, params, field_key, budget)
        digits = integer_literal_value(args[1])
        if digits is None:
            raise FormulaError(
                FormulaErrorCode.SYNTAX_ERROR,
                field_key=field_key,
                position=args[1].position,
                message="ROUND 的位数必须是整数常量",
            )
        quantum = Decimal(1).scaleb(-digits)
        try:
            return value.quantize(quantum, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            raise _range_error(field_key, args[0])

    arguments = [
        _eval(argument, values, params, field_key, budget) for argument in args
    ]
    if name == "sum":
        total = Decimal(0)
        for argument in arguments:
            total += argument
        return total
    if name == "min":
        return min(arguments)
    if name == "max":
        return max(arguments)
    if name == "abs":
        return abs(arguments[0])
    raise FormulaError(
        FormulaErrorCode.UNKNOWN_FUNCTION,
        field_key=field_key,
        position=position,
        params={"function": name},
    )
