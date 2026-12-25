"""Read module headers from Verilog and SystemVerilog source."""

from __future__ import annotations

import re
from pathlib import Path

from .expr import Constants, Unknown
from .hdl import Lines, Module, Port, SourceFile, make_vector, read_text

_COMMENT_OR_STRING = re.compile(r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.S)
_ATTRIBUTE = re.compile(r"\(\*(?!\s*\)).*?\*\)", re.S)
# Not re.I, which is several times slower on large generated netlists.
_PIN_ATTRIBUTE = re.compile(r"\b(?:PACKAGE_PIN|LOC|IOSTANDARD|package_pin|loc|iostandard)\b")
_DIRECTIVE = re.compile(r"\s*`(ifdef|ifndef|elsif|else|endif|define|undef|include)\b(.*)")
_MODULE = re.compile(r"\b(?:macro)?module\s+(?:automatic\s+|static\s+)?([A-Za-z_][\w$]*)")
_INSTANCE = re.compile(r"\b([A-Za-z_][\w$]*)\s*(?:#\s*\(|[A-Za-z_][\w$]*\s*(?:\[[^\]]*\]\s*)?\()")
_BODY_CONSTANT = re.compile(r"\b(?:localparam|parameter)\b([^;]*);")
_BODY_PORT_START = re.compile(r"\b(?:input|output|inout)\b")
_BODY_PORT = re.compile(r"\b(?:input|output|inout)\b[^;]*;")
_TOKEN = re.compile(r"[A-Za-z_][\w$]*(?:::[A-Za-z_][\w$]*)*(?:\.[A-Za-z_]\w*)?|\S")

_DIRECTIONS = {"input", "output", "inout"}
_BIT_TYPES = {
    "wire", "tri", "tri0", "tri1", "wand", "wor", "triand", "trior", "supply0",
    "supply1", "uwire", "var", "reg", "logic", "bit", "signed", "unsigned",
}  # fmt: skip
_OPEN = {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}


def _blank(text: str) -> str:
    return re.sub(r"[^\n]", " ", text)


def _strip_comments(text: str) -> str:
    return _COMMENT_OR_STRING.sub(
        lambda m: m.group() if m.group()[0] == '"' else _blank(m.group()), text
    )


def _preprocess(
    text: str, path: Path, defines: dict[str, str], skipped: dict[str, str], depth: int = 0
) -> str:
    """Blank out directives and inactive branches, and collect the macros.

    ``skipped`` receives the ports declared in inactive `ifdef branches, with
    the macro that would enable each one.
    """
    lines = text.split("\n")
    # For each open `ifdef: is this branch active, was any branch taken, and
    # the macro that enables it.
    stack: list[tuple[bool, bool, str]] = []
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        match = _DIRECTIVE.match(line)
        active = all(s[0] for s in stack)
        if not match:
            out.append(line if active else "")
            macro_name = next((s[2] for s in stack if not s[0]), "")
            if macro_name and _BODY_PORT_START.search(line):
                for word in re.findall(r"[A-Za-z_][\w$]*", line):
                    skipped.setdefault(word, macro_name)
            i += 1
            continue
        kind, rest = match.group(1), match.group(2)
        used = 1
        while kind == "define" and rest.endswith("\\") and i + used < len(lines):
            rest = rest[:-1] + " " + lines[i + used]
            used += 1
        name = (rest.split() or [""])[0]
        tail = ""
        if kind in ("ifdef", "ifndef"):
            taken = (name in defines) == (kind == "ifdef")
            stack.append((taken, taken, name if kind == "ifdef" else ""))
            tail = rest.strip()[len(name) :]
        elif kind == "elsif" and stack:
            taken = not stack[-1][1] and name in defines
            stack[-1] = (taken, stack[-1][1] or taken, name)
            tail = rest.strip()[len(name) :]
        elif kind == "else" and stack:
            stack[-1] = (not stack[-1][1], True, "")
            tail = rest
        elif kind == "endif" and stack:
            stack.pop()
            tail = rest
        elif active and kind == "define":
            macro = re.match(r"\s*([A-Za-z_]\w*)(\([^)]*\))?(.*)", rest, re.S)
            if macro:
                # A macro with arguments is defined, but has no usable value.
                value = "" if macro.group(2) else macro.group(3).strip()
                defines[macro.group(1)] = value
        elif active and kind == "undef":
            defines.pop(name, None)
        elif active and kind == "include" and depth < 16:
            target = path.parent / rest.strip().strip('"<>')
            if target.is_file():
                included = _strip_comments(read_text(target))
                _preprocess(included, target, defines, skipped, depth + 1)
        # Code may follow a condition on the same line.
        tail = tail if tail.strip() and all(s[0] for s in stack) else ""
        if tail.strip().startswith("`"):
            lines[i + used - 1] = tail
            out += [""] * (used - 1)
            i += used - 1
            continue
        out.append(tail)
        out += [""] * (used - 1)
        i += used
    return "\n".join(out)


def _group_end(text: str, start: int) -> int:
    """Index just past the bracket that closes the one at ``start``."""
    depth = 0
    for match in re.finditer(r'"(?:\\.|[^"\\\n])*"|[()\[\]{}]', text[start:]):
        depth += _OPEN.get(match.group(), 0)
        if depth == 0:
            return start + match.end()
    return len(text)


def _split(text: str, start: int, end: int) -> list[tuple[int, str]]:
    """Split on commas outside brackets, keeping the position of each item."""
    items, depth, begin = [], 0, start
    for match in re.finditer(r'"(?:\\.|[^"\\\n])*"|[()\[\]{},]', text[start:end]):
        depth += _OPEN.get(match.group(), 0)
        if match.group() == "," and depth == 0:
            items.append((begin, text[begin : start + match.start()]))
            begin = start + match.end()
    items.append((begin, text[begin:end]))
    return [(pos, item) for pos, item in items if item.strip()]


def _top_level_equals(text: str) -> int:
    depth = 0
    for match in re.finditer(r"[()\[\]{}]|[=!<>]=|=", text):
        depth += _OPEN.get(match.group(), 0)
        if match.group() == "=" and depth == 0:
            return match.start()
    return -1


def _read_constants(constants: Constants, items: list[tuple[int, str]]) -> None:
    for _, item in items:
        equals = _top_level_equals(item)
        names = re.findall(r"[A-Za-z_][\w$]*", re.sub(r"\[[^\]]*\]", " ", item[:equals]))
        if equals > 0 and names:
            constants.define(names[-1], item[equals + 1 :])


class _Declaration:
    """The direction and type that a port list item gives to the next ones."""

    def __init__(self) -> None:
        self.direction = ""
        self.packed: list[str] = []
        self.opaque = False


def _read_port(item: str, line: int, current: _Declaration, constants: Constants) -> Port | None:
    equals = _top_level_equals(item)
    text = (item if equals < 0 else item[:equals]).strip()
    unpacked = 0
    while text.endswith("]"):
        text = text[: text.rfind("[")].rstrip()
        unpacked += 1
    ranges = re.findall(r"\[([^\]]*)\]", text)
    words = _TOKEN.findall(re.sub(r"\[[^\]]*\]", " ", text))
    if not words or not re.match(r"[A-Za-z_]", words[-1]):
        return None
    name, before = words[-1], words[:-1]
    if before or ranges:
        direction = before.pop(0) if before and before[0] in _DIRECTIONS else ""
        types = [w for w in before if w not in _BIT_TYPES]
        current.direction = direction or ("interface" if types else current.direction)
        current.packed = ranges
        current.opaque = bool(types)
    port = Port(name, current.direction, line)
    if current.opaque or unpacked or len(current.packed) > 1:
        port.kind = "opaque"
    elif current.packed:
        left, colon, right = current.packed[0].partition(":")
        try:
            if not colon:
                raise Unknown("not a range")
            make_vector(port, constants.integer(left), constants.integer(right))
        except Unknown:
            port.kind = "opaque"
    return port


def read(
    path: Path,
    text: str,
    params: dict[str, str] | None = None,
    defines: dict[str, str] | None = None,
) -> SourceFile:
    macros = dict(defines or {})
    skipped: dict[str, str] = {}
    text = _preprocess(_strip_comments(text), path, macros, skipped)
    has_pin_attributes = any(_PIN_ATTRIBUTE.search(m.group()) for m in _ATTRIBUTE.finditer(text))
    text = _ATTRIBUTE.sub(lambda m: _blank(m.group()), text)

    lines = Lines(text)
    source = SourceFile([], set())
    headers = list(_MODULE.finditer(text))
    for header, following in zip(headers, [*headers[1:], None]):
        limit = following.start() if following else len(text)
        close = re.compile(r"\bendmodule\b").search(text, header.end(), limit)
        end = close.start() if close else limit
        module = Module(
            header.group(1),
            path,
            lines.line(header.start()),
            "verilog",
            has_pin_attributes=has_pin_attributes,
            skipped=skipped,
        )
        source.modules.append(module)

        constants = Constants(overrides=params)
        for name, value in macros.items():
            constants.define("`" + name, value)
        pos = header.end()
        while match := re.compile(r"\s*import\b[^;]*;").match(text, pos):
            pos = match.end()
        if match := re.compile(r"\s*#\s*(?=\()").match(text, pos):
            pos = _group_end(text, match.end())
            _read_constants(constants, _split(text, match.end() + 1, pos - 1))
        items: list[tuple[int, str]] = []
        listed: set[str] | None = None
        if match := re.compile(r"\s*(?=\()").match(text, pos):
            pos = _group_end(text, match.end())
            items = _split(text, match.end() + 1, pos - 1)
        body = text[pos:end]
        for match in _BODY_CONSTANT.finditer(body):
            _read_constants(constants, _split(match.group(1), 0, len(match.group(1))))
        if items and not any(
            re.match(r"\s*(?:input|output|inout)\b|\s*[\w$:.]+\s+\w", item) for _, item in items
        ):
            # Verilog-1995 style: names in the header, directions in the body.
            # Functions in the body declare inputs too, so check the names.
            listed = {item.strip() for _, item in items}
            items = []
            for match in _BODY_PORT.finditer(body):
                items += _split(text, pos + match.start(), pos + match.end() - 1)

        current = _Declaration()
        for start, item in items:
            start += len(item) - len(item.lstrip())
            line = lines.line(start)
            port = _read_port(item.strip(), line, current, constants)
            if port and (listed is None or port.name in listed):
                module.ports.append(port)
        source.instances.update((module.name, m.group(1)) for m in _INSTANCE.finditer(body))
    return source
