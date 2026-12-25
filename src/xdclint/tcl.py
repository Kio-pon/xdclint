"""A small Tcl reader covering the subset that Vivado accepts in XDC files.

It splits a script into commands and words and keeps the position of each one.
It never runs anything: evaluation is done by :mod:`xdclint.xdc`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Vivado reads "led[0]" and "led[*]" as names, although plain Tcl would treat
# the brackets as command substitution.
_INDEX = re.compile(r"\[\s*(?:\d+|\*|\d+\s*:\s*\d+)\s*\]")
_VARIABLE = re.compile(r"\$(?:\{([^}]*)\}|((?:::)?[A-Za-z0-9_]+(?:::[A-Za-z0-9_]+)*))")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r"}


class TclError(Exception):
    def __init__(self, message: str, pos: int):
        super().__init__(message)
        self.message = message
        self.pos = pos


@dataclass
class Var:
    name: str


@dataclass
class Sub:
    """A command substitution: ``[get_ports clk]``."""

    commands: list[Command]


@dataclass
class Word:
    pos: int
    braced: bool = False
    # Literal strings, Var and Sub, to be joined in order.
    parts: list = field(default_factory=list)

    @property
    def literal(self) -> str | None:
        """The text of the word if it needs no evaluation."""
        if all(isinstance(p, str) for p in self.parts):
            return "".join(self.parts)
        return None


@dataclass
class Command:
    pos: int
    words: list[Word]


class Reader:
    def __init__(self, text: str):
        self.text = text
        self.i = 0

    def script(self) -> tuple[list[Command], list[TclError]]:
        """Read every command, resuming on the next line after a syntax error."""
        commands: list[Command] = []
        errors: list[TclError] = []
        while True:
            self._skip_separators()
            if self.i >= len(self.text):
                return commands, errors
            start = self.i
            try:
                commands.append(self._command(nested=False))
            except TclError as err:
                errors.append(err)
                newline = self.text.find("\n", start)
                self.i = len(self.text) if newline < 0 else newline + 1

    # -- helpers ---------------------------------------------------------

    def _continuation(self) -> bool:
        return self.text.startswith("\\\n", self.i)

    def _skip_blanks(self) -> None:
        while self.i < len(self.text):
            if self._continuation():
                self.i += 2
            elif self.text[self.i] in " \t\f\v":
                self.i += 1
            else:
                return

    def _skip_separators(self) -> None:
        """Skip blank lines, semicolons and comments before a command."""
        while self.i < len(self.text):
            self._skip_blanks()
            char = self.text[self.i : self.i + 1]
            if char in ("\n", ";") and char:
                self.i += 1
            elif char == "#":
                while self.i < len(self.text) and self.text[self.i] != "\n":
                    self.i += 2 if self.text[self.i] == "\\" else 1
            else:
                return

    def _command(self, nested: bool) -> Command:
        command = Command(self.i, [])
        while True:
            self._skip_blanks()
            char = self.text[self.i : self.i + 1]
            if not char or char in "\n;" or (nested and char == "]"):
                return command
            command.words.append(self._word(nested))

    def _word(self, nested: bool) -> Word:
        char = self.text[self.i]
        if char == "{":
            return self._braced(nested)
        if char == '"':
            return self._quoted(nested)
        word = Word(self.i)
        ends = " \t\f\v\n;" + ("]" if nested else "")
        self._parts(word, ends)
        return word

    def _after_group(self, nested: bool, what: str) -> None:
        char = self.text[self.i : self.i + 1]
        if not char or char in " \t\f\v\n;" or (nested and char == "]"):
            return
        if self._continuation():
            return
        raise TclError(f"extra characters after closing {what}", self.i)

    def _braced(self, nested: bool) -> Word:
        start = self.i
        depth = 0
        while self.i < len(self.text):
            char = self.text[self.i]
            if char == "\\":
                self.i += 2
                continue
            self.i += 1
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    body = self.text[start + 1 : self.i - 1].replace("\\\n", " ")
                    self._after_group(nested, "brace")
                    return Word(start, True, [body])
        raise TclError("missing closing brace '}'", start)

    def _quoted(self, nested: bool) -> Word:
        word = Word(self.i)
        self.i += 1
        self._parts(word, '"')
        if self.i >= len(self.text):
            raise TclError("missing closing quote '\"'", word.pos)
        self.i += 1
        self._after_group(nested, "quote")
        return word

    def _parts(self, word: Word, ends: str) -> None:
        literal: list[str] = []

        def flush() -> None:
            if literal:
                word.parts.append("".join(literal))
                literal.clear()

        while self.i < len(self.text) and self.text[self.i] not in ends:
            char = self.text[self.i]
            if char == "\\":
                if self._continuation():
                    if ends != '"':
                        break
                    literal.append(" ")
                    self.i += 2
                    continue
                following = self.text[self.i + 1 : self.i + 2]
                literal.append(_ESCAPES.get(following, following))
                self.i += 2
            elif char == "[":
                index = _INDEX.match(self.text, self.i)
                if index:
                    literal.append(re.sub(r"\s", "", index.group()))
                    self.i = index.end()
                else:
                    flush()
                    word.parts.append(self._substitution())
            elif char == "$" and (var := _VARIABLE.match(self.text, self.i)):
                flush()
                word.parts.append(Var(var.group(1) or var.group(2)))
                self.i = var.end()
            else:
                literal.append(char)
                self.i += 1
        flush()

    def _substitution(self) -> Sub:
        start = self.i
        self.i += 1
        commands: list[Command] = []
        while True:
            self._skip_separators()
            if self.i >= len(self.text):
                raise TclError("missing closing bracket ']'", start)
            if self.text[self.i] == "]":
                self.i += 1
                return Sub(commands)
            commands.append(self._command(nested=True))


def split_list(text: str) -> list[str]:
    """Split a Tcl list into its elements. Unbalanced input is split on spaces."""
    items: list[str] = []
    i, n = 0, len(text)
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        if text[i] == "{":
            depth, j = 0, i
            while j < n:
                depth += {"{": 1, "}": -1}.get(text[j], 0)
                j += 1
                if depth == 0:
                    break
            if depth:
                return text.split()
            items.append(text[i + 1 : j - 1])
            i = j
        elif text[i] == '"':
            j = text.find('"', i + 1)
            if j < 0:
                return text.split()
            items.append(text[i + 1 : j])
            i = j + 1
        else:
            j = i
            while j < n and not text[j].isspace():
                j += 2 if text[j] == "\\" else 1
            items.append(re.sub(r"\\(.)", r"\1", text[i:j]))
            i = j
    return items


def join_list(items: list[str]) -> str:
    return " ".join("{" + s + "}" if not s or re.search(r"\s", s) else s for s in items)
