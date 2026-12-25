"""Constant integer expressions, as used in Verilog and VHDL port ranges."""

from __future__ import annotations

import re
from collections.abc import Callable

Value = int | str
Lookup = Callable[[str], Value]


class Unknown(Exception):
    """The expression needs something that a static check does not have."""


_VERILOG = re.compile(
    r"""\s*(?:
      (?P<sized>(?:\d[\d_]*)?\s*'[sS]?[bBoOdDhH]\s*[0-9a-fA-F_]+)
    | (?P<fill>'[01])
    | (?P<int>\d[\d_]*)(?![\d.])
    | (?P<str>"[^"]*")
    | (?P<name>[`$]?[A-Za-z_][\w$]*)
    | (?P<op>\*\*|<<<|>>>|<<|>>|<=|>=|===|!==|==|!=|&&|\|\||[-+*/%()?:<>&|^~!])
    )""",
    re.X,
)
_VHDL = re.compile(
    r"""\s*(?:
      (?P<based>\d+\#[0-9a-fA-F_]+\#)
    | (?P<int>\d[\d_]*)(?![\d.])
    | (?P<str>"[^"]*")
    | (?P<name>[A-Za-z]\w*)
    | (?P<op>\*\*|/=|<=|>=|[-+*/()=<>])
    )""",
    re.X,
)
_BASES = {"b": 2, "o": 8, "d": 10, "h": 16}

# Binary operators and how tightly they bind.
_VERILOG_OPS = {
    "||": 1, "&&": 2, "|": 3, "^": 4, "&": 5,
    "==": 6, "!=": 6, "===": 6, "!==": 6,
    "<": 7, "<=": 7, ">": 7, ">=": 7,
    "<<": 8, ">>": 8, "<<<": 8, ">>>": 8,
    "+": 9, "-": 9, "*": 10, "/": 10, "%": 10, "**": 11,
}  # fmt: skip
_VHDL_OPS = {
    "and": 1, "or": 1, "xor": 1,
    "=": 2, "/=": 2, "<": 2, "<=": 2, ">": 2, ">=": 2,
    "+": 4, "-": 4, "*": 5, "/": 5, "mod": 5, "rem": 5, "**": 6,
}  # fmt: skip


def _divide(a: int, b: int) -> int:
    if b == 0:
        raise Unknown("division by zero")
    quotient = abs(a) // abs(b)
    return quotient if (a < 0) == (b < 0) else -quotient


def _bounded(op: str, a: int, b: int) -> int:
    if not 0 <= b <= 256:
        raise Unknown(f"operand of {op} out of range")
    return a**b if op == "**" else a << b if op.startswith("<") else a >> b


def _apply(op: str, a: Value, b: Value, vhdl: bool) -> int:
    if op in ("==", "===") or (vhdl and op == "="):
        return int(a == b)
    if op in ("!=", "!==") or (vhdl and op == "/="):
        return int(a != b)
    if isinstance(a, str) or isinstance(b, str):
        raise Unknown("arithmetic on a string")
    if op in ("**", "<<", "<<<", ">>", ">>>"):
        return _bounded(op, a, b)
    if op == "/":
        return _divide(a, b)
    if op in ("%", "rem"):
        return a - b * _divide(a, b)
    if op == "mod":
        if b == 0:
            raise Unknown("division by zero")
        return a % b
    return int(
        {
            "||": lambda: bool(a or b),
            "or": lambda: bool(a or b),
            "&&": lambda: bool(a and b),
            "and": lambda: bool(a and b),
            "xor": lambda: bool(a) != bool(b),
            "|": lambda: a | b,
            "^": lambda: a ^ b,
            "&": lambda: a & b,
            "<": lambda: a < b,
            "<=": lambda: a <= b,
            ">": lambda: a > b,
            ">=": lambda: a >= b,
            "+": lambda: a + b,
            "-": lambda: a - b,
            "*": lambda: a * b,
        }[op]()
    )


class _Parser:
    def __init__(self, text: str, lookup: Lookup, vhdl: bool):
        self.lookup = lookup
        self.vhdl = vhdl
        self.ops = _VHDL_OPS if vhdl else _VERILOG_OPS
        self.tokens = self._tokens(text, _VHDL if vhdl else _VERILOG)
        self.i = 0

    @staticmethod
    def _tokens(text: str, pattern: re.Pattern) -> list[tuple[str, str]]:
        tokens, pos, text = [], 0, text.rstrip()
        while pos < len(text):
            match = pattern.match(text, pos)
            if not match:
                raise Unknown(f"cannot read {text[pos:]!r}")
            tokens.append((match.lastgroup or "", match.group(match.lastgroup or 0)))
            pos = match.end()
        return tokens

    def peek(self) -> tuple[str, str]:
        return self.tokens[self.i] if self.i < len(self.tokens) else ("end", "")

    def take(self) -> tuple[str, str]:
        token = self.peek()
        self.i += 1
        return token

    def expect(self, text: str) -> None:
        if self.take()[1] != text:
            raise Unknown(f"expected {text!r}")

    def operator(self) -> str:
        kind, text = self.peek()
        text = text.lower() if self.vhdl else text
        return text if kind in ("op", "name") and text in self.ops else ""

    def expression(self, floor: int = 0) -> Value:
        left = self.unary()
        while (op := self.operator()) and self.ops[op] > floor:
            self.take()
            left = _apply(op, left, self.expression(self.ops[op]), self.vhdl)
        if floor == 0 and not self.vhdl and self.peek()[1] == "?":
            self.take()
            yes = self.expression()
            self.expect(":")
            no = self.expression()
            return yes if left else no
        return left

    def unary(self) -> Value:
        kind, text = self.take()
        if kind == "op" and text == "(":
            value = self.expression()
            self.expect(")")
            return value
        if (kind == "op" and text in "-+!~") or (self.vhdl and text.lower() == "not"):
            # VHDL's sign applies to a whole term: -2**2 is -(2**2).
            value = self.expression(5) if self.vhdl else self.unary()
            if isinstance(value, str):
                raise Unknown("sign on a string")
            return {"-": -value, "+": value, "~": ~value}.get(text, int(not value))
        if kind == "int":
            return int(text.replace("_", ""))
        if kind == "sized":
            base, digits = re.search(r"'s?([bodh])\s*(\w+)", text.replace("_", "").lower()).groups()
            try:
                return int(digits, _BASES[base])
            except ValueError:
                raise Unknown(f"bad literal {text}") from None
        if kind == "based":
            base_text, digits, _ = text.replace("_", "").split("#")
            try:
                return int(digits, int(base_text))
            except ValueError:
                raise Unknown(f"bad literal {text}") from None
        if kind == "str":
            return text[1:-1]
        if kind == "name" and text == "$clog2":
            self.expect("(")
            value = self.expression()
            self.expect(")")
            if isinstance(value, str) or value < 0:
                raise Unknown("$clog2 of a bad value")
            return max(value - 1, 0).bit_length()
        if kind == "name" and self.peek()[1] != "(":
            return self.lookup(text)
        raise Unknown(f"cannot evaluate {text!r}")


def evaluate(text: str, lookup: Lookup, vhdl: bool = False) -> Value:
    parser = _Parser(text, lookup, vhdl)
    try:
        value = parser.expression()
    except RecursionError:
        raise Unknown("expression is nested too deeply or refers to itself") from None
    if parser.i < len(parser.tokens):
        raise Unknown(f"cannot read {parser.peek()[1]!r}")
    return value


class Constants:
    """Named constants that are evaluated when first needed."""

    def __init__(self, vhdl: bool = False, overrides: dict[str, str] | None = None):
        self.vhdl = vhdl
        self.text: dict[str, str] = {}
        self.overrides = {self._key(k): v for k, v in (overrides or {}).items()}

    def _key(self, name: str) -> str:
        return name.lower() if self.vhdl else name

    def define(self, name: str, text: str) -> None:
        self.text.setdefault(self._key(name), text)

    def lookup(self, name: str) -> Value:
        key = self._key(name)
        if self.vhdl and key in ("true", "false"):
            return int(key == "true")
        text = self.overrides.get(key, self.text.get(key))
        if text is None:
            raise Unknown(f"{name} is not defined")
        return evaluate(text, self.lookup, self.vhdl)

    def integer(self, text: str) -> int:
        value = evaluate(text, self.lookup, self.vhdl)
        if isinstance(value, str):
            raise Unknown("expected an integer")
        return value
