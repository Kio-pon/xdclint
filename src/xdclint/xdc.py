"""Collect port constraints from XDC files."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .expr import Unknown, evaluate
from .hdl import Lines, read_text
from .tcl import Command, Reader, Sub, Var, Word, join_list, split_list

# Tcl commands that Vivado does not accept in an XDC file. UG903: "XDC files
# only accept the set, list, and expr built-in Tcl commands."
TCL_ONLY = {
    "after", "append", "array", "catch", "close", "concat", "dict", "error",
    "eval", "exec", "exit", "file", "for", "foreach", "format", "global", "if",
    "incr", "info", "join", "lappend", "lassign", "lindex", "llength", "lrange",
    "lreplace", "lsearch", "lsort", "namespace", "open", "package", "proc",
    "puts", "regexp", "regsub", "return", "scan", "source", "split", "string",
    "subst", "switch", "unset", "uplevel", "upvar", "variable", "while",
}  # fmt: skip
# The subset above whose arguments contain commands that are not read here.
_BLOCKS = {
    "catch",
    "eval",
    "for",
    "foreach",
    "if",
    "namespace",
    "proc",
    "source",
    "switch",
    "while",
}

_PORT_NAME = re.compile(r"[^\[\]]+(?:\[[^\[\]]+\])*")
_PORT_FLAGS = {"-quiet", "-verbose"}


@dataclass(frozen=True)
class Location:
    path: Path
    line: int
    column: int


@dataclass
class Pattern:
    """One name or wildcard given to get_ports."""

    text: str
    where: Location
    quiet: bool = False

    def __post_init__(self) -> None:
        self.wild = "*" in self.text or "?" in self.text
        translated = "".join({"*": ".*", "?": "."}.get(c, re.escape(c)) for c in self.text)
        # A bus name on its own stands for every bit of the bus.
        self._regex = re.compile(translated + r"(?:\[[^\]]*\])*", re.S)

    def matches(self, name: str) -> bool:
        return self._regex.fullmatch(name) is not None


class Ports:
    """The value of get_ports."""

    def __init__(self, patterns: list[Pattern], known: bool = True):
        self.patterns = patterns
        # False if the ports are selected in a way that is not evaluated here,
        # such as -filter or -of_objects.
        self.known = known


@dataclass
class Assignment:
    """One property set on one get_ports pattern."""

    value: str
    pattern: Pattern
    where: Location


@dataclass
class Problem:
    rule: str
    message: str
    where: Location


@dataclass
class Constraints:
    references: list[Pattern] = field(default_factory=list)
    pins: list[Assignment] = field(default_factory=list)
    standards: list[Assignment] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    # Places where a pin or an I/O standard may be set without us knowing it.
    unread_pins: list[Location] = field(default_factory=list)
    unread_standards: list[Location] = field(default_factory=list)


class _File:
    def __init__(self, path: Path, variables: dict, result: Constraints):
        self.path = path
        self.text = read_text(path)
        self.lines = Lines(self.text)
        self.variables = variables
        self.result = result

    def where(self, pos: int) -> Location:
        return Location(self.path, self.lines.line(pos), self.lines.column(pos))

    def problem(self, rule: str, message: str, pos: int) -> None:
        self.result.problems.append(Problem(rule, message, self.where(pos)))

    def run(self) -> None:
        commands, errors = Reader(self.text).script()
        for error in errors:
            self.problem("syntax", error.message, error.pos)
        for command in commands:
            self.command(command)

    # -- evaluation: a value is a string, a Ports, or None if unknown ------

    def script(self, commands: list[Command]):
        value = ""
        for command in commands:
            value = self.command(command)
        return value

    def word(self, word: Word):
        if word.braced or word.literal is not None:
            return word.literal
        values = [self._part(part) for part in word.parts]
        if len(values) == 1:
            return values[0]
        if all(isinstance(v, str) for v in values):
            return "".join(values)
        return None

    def _part(self, part):
        if isinstance(part, Var):
            return self.variables.get(part.name)
        if isinstance(part, Sub):
            return self.script(part.commands)
        return part

    def command(self, command: Command):
        words = self._drop_comment(command)
        if not words:
            return ""
        name = self.word(words[0])
        if not isinstance(name, str):
            return None
        if len(words) == 1 and re.fullmatch(r"\d+|\*", name):
            return f"[{name}]"  # led[$i]: an index, not a command
        if name in TCL_ONLY:
            self.problem(
                "unsupported-command",
                f"'{name}' is not accepted in an XDC file; move it to a .tcl constraints file",
                command.pos,
            )
        if name in _BLOCKS:
            self.result.unread_pins.append(self.where(command.pos))
            self.result.unread_standards.append(self.where(command.pos))
            return None
        args = words[1:]
        if name == "get_ports":
            return self.get_ports(args)
        if name in ("all_inputs", "all_outputs"):
            return Ports([], False)
        values = [self.word(arg) for arg in args]
        if name == "set_property":
            self.set_property(args, values, command)
        elif name == "set" and values and isinstance(values[0], str):
            if len(values) == 2:
                self.variables[values[0]] = values[1]
            return self.variables.get(values[0])
        elif name == "list":
            return self._list(values)
        elif name == "expr" and all(isinstance(v, str) for v in values):
            return self._expr(" ".join(values))
        return None

    def _drop_comment(self, command: Command) -> list[Word]:
        for i, word in enumerate(command.words):
            if i == 0 or not word.parts or self.text[word.pos] in '{"':
                continue
            hash_part = next(
                (n for n, p in enumerate(word.parts) if isinstance(p, str) and p[:1] == "#"),
                None,
            )
            if hash_part is None or (hash_part and not isinstance(word.parts[0], Sub)):
                continue
            self.problem(
                "trailing-comment",
                "a comment after a command needs a semicolon first (';#'); "
                "without it the comment is passed to the command as arguments",
                word.pos,
            )
            kept = [Word(word.pos, False, word.parts[:hash_part])] if hash_part else []
            return command.words[:i] + kept
        return command.words

    def _list(self, values: list):
        if any(v is None for v in values):
            return None
        ports = [v for v in values if isinstance(v, Ports)]
        if ports:
            return Ports([p for v in ports for p in v.patterns], all(v.known for v in ports))
        return join_list(values)

    def _expr(self, text: str) -> str | None:
        def undefined(name: str):
            raise Unknown(name)

        try:
            return str(evaluate(text, undefined))
        except Unknown:
            return None

    def get_ports(self, args: list[Word]) -> Ports:
        patterns: list[Pattern] = []
        flags: set[str] = set()
        known = True
        names_given = 0
        for arg in args:
            value = self.word(arg)
            if not (isinstance(value, str) and value.startswith("-") and not arg.braced):
                names_given += 1
                if names_given == 2 and known:
                    self.problem(
                        "syntax",
                        "get_ports takes one list of names; put braces around several names",
                        arg.pos,
                    )
                if names_given > 1:
                    continue
            if isinstance(value, Ports):
                patterns += value.patterns
                known = known and value.known
            elif value is None:
                known = False
            elif value.startswith("-") and not arg.braced:
                flags.add(value)
                known = known and value in _PORT_FLAGS
            elif known:
                for name in split_list(value):
                    patterns.append(Pattern(name, self.where(arg.pos)))
        if not known:
            return Ports([], False)
        if not patterns:
            return Ports([Pattern("*", self.where(args[0].pos), True)] if args else [], bool(args))
        good = []
        for pattern in patterns:
            pattern.quiet = pattern.quiet or "-quiet" in flags
            if _PORT_NAME.fullmatch(pattern.text):
                good.append(pattern)
                self.result.references.append(pattern)
            else:
                self.result.problems.append(
                    Problem(
                        "syntax",
                        f"malformed port name '{pattern.text}': "
                        "the brackets do not match, so no port is selected",
                        pattern.where,
                    )
                )
        return Ports(good)

    def set_property(self, args: list[Word], values: list, command: Command) -> None:
        where = self.where(command.pos)
        from_dict = None
        plain = []
        i = 0
        while i < len(values):
            text = args[i].literal if not args[i].braced else None
            if text == "-dict" and i + 1 < len(values):
                from_dict = values[i + 1]
                i += 2
                if not isinstance(from_dict, str):
                    self._unread(values[-1], where)
                    return
            elif text in ("-quiet", "-verbose"):
                i += 1
            else:
                plain.append(values[i])
                i += 1
        if from_dict is not None:
            items = split_list(from_dict)
            if len(items) % 2:
                self.problem(
                    "syntax",
                    "the -dict argument needs a value for every property name",
                    command.pos,
                )
            pairs = list(zip(items[::2], items[1::2]))
            objects = plain[0] if plain else None
        elif len(plain) >= 3:
            pairs, objects = [(plain[0], plain[1])], plain[2]
        else:
            return
        if objects is None:
            # LOC is mostly set on cells; the other two are set on ports.
            pairs = [p for p in pairs if str(p[0]).upper() != "LOC"]
            objects = Ports([], False)
        if not isinstance(objects, Ports):
            return
        for name, value in pairs:
            key = name.upper() if isinstance(name, str) else ""
            if key in ("PACKAGE_PIN", "LOC"):
                target, unread = self.result.pins, self.result.unread_pins
            elif key == "IOSTANDARD":
                target, unread = self.result.standards, self.result.unread_standards
            else:
                continue
            if not objects.known or (value is None and key != "IOSTANDARD"):
                unread.append(where)
            for pattern in objects.patterns:
                if value != "":
                    text = value.upper() if isinstance(value, str) else ""
                    target.append(Assignment(text, pattern, where))

    def _unread(self, objects, where: Location) -> None:
        if isinstance(objects, Ports):
            self.result.unread_pins.append(where)
            self.result.unread_standards.append(where)


def read(paths: list[Path]) -> Constraints:
    """Read XDC files in the order given, as Vivado does."""
    result = Constraints()
    variables: dict = {}
    for path in paths:
        _File(path, variables, result).run()
    return result
