"""Recursive-descent parser for the formula language.

Grammar (V1)::

    expression  := comparison
    comparison  := additive (comparison_op additive)?
    additive    := multiplicative (("+" | "-") multiplicative)*
    multiplicative := unary (("*" | "/") unary)*
    unary       := ("+" | "-") unary | primary
    primary     := number | identifier | parameter
                 | "(" expression ")"
                 | function "(" arguments? ")"

Chained comparisons are rejected. Unknown functions and arity errors are
detected here because the whitelist is static. Field and parameter existence
is checked later against the run catalog.
"""

from dataclasses import dataclass
from decimal import Decimal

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
    FUNCTIONS,
    MAX_NESTING_DEPTH,
    ROUND_DIGITS_MAX,
    ROUND_DIGITS_MIN,
)
from app.services.payroll.formula.errors import FormulaError
from app.services.payroll.formula.tokenizer import Token, TokenType

_COMPARISON_TYPES = frozenset(
    {
        TokenType.EQUAL,
        TokenType.NOT_EQUAL,
        TokenType.LESS,
        TokenType.LESS_EQUAL,
        TokenType.GREATER,
        TokenType.GREATER_EQUAL,
    }
)


@dataclass(frozen=True, slots=True)
class ParsedFormula:
    ast: Expression
    field_refs: tuple[FieldRef, ...]
    parameter_refs: tuple[ParameterRef, ...]
    token_count: int


class _Parser:
    def __init__(self, tokens: list[Token], *, field_key: str) -> None:
        self._tokens = tokens
        self._index = 0
        self._field_key = field_key
        self._field_refs: list[FieldRef] = []
        self._parameter_refs: list[ParameterRef] = []

    @property
    def _current(self) -> Token:
        return self._tokens[self._index]

    def _advance(self) -> Token:
        token = self._tokens[self._index]
        self._index += 1
        return token

    def _match(self, *types: TokenType) -> Token | None:
        if self._current.type in types:
            return self._advance()
        return None

    def _expect(self, token_type: TokenType, message: str) -> Token:
        token = self._current
        if token.type is not token_type:
            raise self._syntax_error(token.position, message)
        return self._advance()

    def _syntax_error(self, position: int, message: str) -> FormulaError:
        return FormulaError(
            FormulaErrorCode.SYNTAX_ERROR,
            field_key=self._field_key,
            position=position,
            message=message,
        )

    def parse(self) -> ParsedFormula:
        if self._current.type is TokenType.EOF:
            raise self._syntax_error(0, "公式不能为空")
        expression = self._parse_comparison(depth=0)
        trailing = self._current
        if trailing.type is not TokenType.EOF:
            raise self._syntax_error(trailing.position, "公式存在多余内容")
        return ParsedFormula(
            ast=expression,
            field_refs=tuple(self._field_refs),
            parameter_refs=tuple(self._parameter_refs),
            token_count=len(self._tokens) - 1,
        )

    def _parse_comparison(self, *, depth: int) -> Expression:
        left = self._parse_additive(depth=depth)
        operator = self._match(*_COMPARISON_TYPES)
        if operator is None:
            return left
        right = self._parse_additive(depth=depth)
        if self._current.type in _COMPARISON_TYPES:
            raise self._syntax_error(
                self._current.position, "不支持链式比较，请使用 IF 嵌套或括号"
            )
        return Comparison(operator.text, left, right, operator.position)

    def _parse_additive(self, *, depth: int) -> Expression:
        expression = self._parse_multiplicative(depth=depth)
        while True:
            operator = self._match(TokenType.PLUS, TokenType.MINUS)
            if operator is None:
                return expression
            right = self._parse_multiplicative(depth=depth)
            expression = BinaryOp(operator.text, expression, right, operator.position)

    def _parse_multiplicative(self, *, depth: int) -> Expression:
        expression = self._parse_unary(depth=depth)
        while True:
            operator = self._match(TokenType.STAR, TokenType.SLASH)
            if operator is None:
                return expression
            right = self._parse_unary(depth=depth)
            expression = BinaryOp(operator.text, expression, right, operator.position)

    def _parse_unary(self, *, depth: int) -> Expression:
        operator = self._match(TokenType.PLUS, TokenType.MINUS)
        if operator is None:
            return self._parse_primary(depth=depth)
        operand = self._parse_unary(depth=depth)
        return UnaryOp(operator.text, operand, operator.position)

    def _parse_primary(self, *, depth: int) -> Expression:
        token = self._current
        if token.type is TokenType.NUMBER:
            self._advance()
            return Number(Decimal(token.text), token.position, token.text)
        if token.type is TokenType.PARAMETER:
            self._advance()
            parameter_reference = ParameterRef(token.text, token.position)
            self._parameter_refs.append(parameter_reference)
            return parameter_reference
        if token.type is TokenType.IDENTIFIER:
            self._advance()
            if self._current.type is TokenType.LPAREN:
                return self._parse_function_call(token, depth=depth)
            field_reference = FieldRef(token.text, token.position)
            self._field_refs.append(field_reference)
            return field_reference
        if token.type is TokenType.LPAREN:
            self._advance()
            self._enter_depth(depth + 1, token.position)
            expression = self._parse_comparison(depth=depth + 1)
            self._expect(TokenType.RPAREN, "缺少右括号")
            return expression
        raise self._syntax_error(token.position, "此处应为数字、字段、参数或括号")

    def _parse_function_call(self, name_token: Token, *, depth: int) -> Expression:
        name = name_token.text.lower()
        spec = FUNCTIONS.get(name)
        if spec is None:
            raise FormulaError(
                FormulaErrorCode.UNKNOWN_FUNCTION,
                field_key=self._field_key,
                position=name_token.position,
                message=f"未知函数 {name_token.text}",
                params={"function": name_token.text},
            )
        self._enter_depth(depth + 1, self._current.position)
        self._expect(TokenType.LPAREN, "缺少左括号")
        arguments: list[Expression] = []
        if self._current.type != TokenType.RPAREN:
            while True:
                arguments.append(self._parse_comparison(depth=depth + 1))
                if self._match(TokenType.COMMA) is None:
                    break
        self._expect(TokenType.RPAREN, "缺少右括号")

        if len(arguments) < spec.min_args or (
            spec.max_args is not None and len(arguments) > spec.max_args
        ):
            raise FormulaError(
                FormulaErrorCode.ARITY_ERROR,
                field_key=self._field_key,
                position=name_token.position,
                message=f"函数 {spec.name} 的参数个数不正确",
                params={"function": spec.name},
            )

        if name == "round":
            self._check_round_digits(arguments[1])
        return FunctionCall(name, tuple(arguments), name_token.position)

    def _check_round_digits(self, digits: Expression) -> None:
        value = integer_literal_value(digits)
        if value is None:
            raise self._syntax_error(digits.position, "ROUND 的位数必须是整数常量")
        if not (ROUND_DIGITS_MIN <= value <= ROUND_DIGITS_MAX):
            raise FormulaError(
                FormulaErrorCode.LIMIT_EXCEEDED,
                field_key=self._field_key,
                position=digits.position,
                message=(
                    f"ROUND 的位数必须在 {ROUND_DIGITS_MIN} 到 {ROUND_DIGITS_MAX} 之间"
                ),
            )

    def _enter_depth(self, depth: int, position: int) -> None:
        if depth > MAX_NESTING_DEPTH:
            raise FormulaError(
                FormulaErrorCode.LIMIT_EXCEEDED,
                field_key=self._field_key,
                position=position,
                message=f"公式嵌套不能超过 {MAX_NESTING_DEPTH} 层",
            )


def parse(tokens: list[Token], *, field_key: str) -> ParsedFormula:
    return _Parser(tokens, field_key=field_key).parse()
