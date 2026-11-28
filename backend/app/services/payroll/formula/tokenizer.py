"""Tokenizer for the payroll formula language.

The tokenizer accepts numbers, ASCII identifiers, ``{parameter}`` references,
the four arithmetic operators, comparisons, parentheses, and commas. Anything
else is a syntax error. Structural limits (expression length, token count,
literal digits) are enforced here before the parser runs.
"""

from dataclasses import dataclass
from enum import StrEnum

from app.services.payroll.errors import FormulaErrorCode
from app.services.payroll.formula.catalog import (
    INTEGER_LITERAL_MAX_DIGITS,
    MAX_EXPRESSION_LENGTH,
    MAX_TOKENS,
)
from app.services.payroll.formula.errors import FormulaError


class TokenType(StrEnum):
    NUMBER = "number"
    IDENTIFIER = "identifier"
    PARAMETER = "parameter"
    PLUS = "+"
    MINUS = "-"
    STAR = "*"
    SLASH = "/"
    LPAREN = "("
    RPAREN = ")"
    COMMA = ","
    EQUAL = "="
    NOT_EQUAL = "<>"
    LESS = "<"
    LESS_EQUAL = "<="
    GREATER = ">"
    GREATER_EQUAL = ">="
    EOF = "eof"


@dataclass(frozen=True, slots=True)
class Token:
    type: TokenType
    text: str
    position: int


_TWO_CHAR_OPERATORS: dict[str, TokenType] = {
    "<=": TokenType.LESS_EQUAL,
    ">=": TokenType.GREATER_EQUAL,
    "<>": TokenType.NOT_EQUAL,
    "==": TokenType.EQUAL,
    "!=": TokenType.NOT_EQUAL,
}

_ONE_CHAR_OPERATORS: dict[str, TokenType] = {
    "+": TokenType.PLUS,
    "-": TokenType.MINUS,
    "*": TokenType.STAR,
    "/": TokenType.SLASH,
    "(": TokenType.LPAREN,
    ")": TokenType.RPAREN,
    ",": TokenType.COMMA,
    "=": TokenType.EQUAL,
    "<": TokenType.LESS,
    ">": TokenType.GREATER,
}

_WHITESPACE = frozenset(" \t\r\n")


def _is_identifier_start(char: str) -> bool:
    return ("a" <= char <= "z") or ("A" <= char <= "Z")


def _is_identifier_char(char: str) -> bool:
    return _is_identifier_start(char) or ("0" <= char <= "9") or char == "_"


def _is_digit(char: str) -> bool:
    return "0" <= char <= "9"


def _syntax_error(position: int, field_key: str, message: str) -> FormulaError:
    return FormulaError(
        FormulaErrorCode.SYNTAX_ERROR,
        field_key=field_key,
        position=position,
        message=message,
    )


def tokenize(expression: str, *, field_key: str) -> list[Token]:
    """Return tokens ending with EOF, enforcing the structural limits."""
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise FormulaError(
            FormulaErrorCode.LIMIT_EXCEEDED,
            field_key=field_key,
            position=MAX_EXPRESSION_LENGTH,
            message=f"公式长度不能超过 {MAX_EXPRESSION_LENGTH} 个字符",
        )

    tokens: list[Token] = []
    index = 0
    length = len(expression)
    while index < length:
        char = expression[index]
        if char in _WHITESPACE:
            index += 1
            continue

        if _is_digit(char):
            start = index
            while index < length and _is_digit(expression[index]):
                index += 1
            if (
                index + 1 < length
                and expression[index] == "."
                and _is_digit(expression[index + 1])
            ):
                index += 1
                while index < length and _is_digit(expression[index]):
                    index += 1
            text = expression[start:index]
            digit_count = sum(1 for char in text if _is_digit(char))
            if digit_count > INTEGER_LITERAL_MAX_DIGITS:
                raise FormulaError(
                    FormulaErrorCode.LIMIT_EXCEEDED,
                    field_key=field_key,
                    position=start,
                    message=f"数字字面量不能超过 {INTEGER_LITERAL_MAX_DIGITS} 位",
                )
            tokens.append(Token(TokenType.NUMBER, text, start))
            _enforce_token_limit(tokens, field_key, start)
            continue

        if _is_identifier_start(char):
            start = index
            index += 1
            while index < length and _is_identifier_char(expression[index]):
                index += 1
            tokens.append(Token(TokenType.IDENTIFIER, expression[start:index], start))
            _enforce_token_limit(tokens, field_key, start)
            continue

        if char == "{":
            start = index
            index += 1
            name_start = index
            while index < length and _is_identifier_char(expression[index]):
                index += 1
            name = expression[name_start:index]
            if not name or index >= length or expression[index] != "}":
                raise _syntax_error(start, field_key, "参数引用格式不正确")
            index += 1
            tokens.append(Token(TokenType.PARAMETER, name, start))
            _enforce_token_limit(tokens, field_key, start)
            continue

        pair = expression[index : index + 2]
        if pair in _TWO_CHAR_OPERATORS:
            tokens.append(Token(_TWO_CHAR_OPERATORS[pair], pair, index))
            index += 2
            _enforce_token_limit(tokens, field_key, index - 2)
            continue

        operator_type = _ONE_CHAR_OPERATORS.get(char)
        if operator_type is not None:
            tokens.append(Token(operator_type, char, index))
            index += 1
            _enforce_token_limit(tokens, field_key, index - 1)
            continue

        raise _syntax_error(index, field_key, f"无法识别的字符 {char!r}")

    tokens.append(Token(TokenType.EOF, "", length))
    return tokens


def _enforce_token_limit(tokens: list[Token], field_key: str, position: int) -> None:
    if len(tokens) > MAX_TOKENS:
        raise FormulaError(
            FormulaErrorCode.LIMIT_EXCEEDED,
            field_key=field_key,
            position=position,
            message=f"公式不能超过 {MAX_TOKENS} 个标记",
        )
