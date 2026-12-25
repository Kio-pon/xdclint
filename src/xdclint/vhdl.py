"""Read entity declarations from VHDL source."""

from __future__ import annotations

import re
from pathlib import Path

from .expr import Constants, Unknown
from .hdl import Lines, Module, Port, SourceFile, make_vector

_COMMENT_OR_STRING = re.compile(r'"[^"\n]*"|--[^\n]*|/\*.*?\*/', re.S)
_ENTITY = re.compile(r"\bentity\s+(\w+)\s+is\b", re.I)
_SECTION = re.compile(r"\s*(generic|port)\s*(?=\()", re.I)
_SUBTYPE = re.compile(r"\bsubtype\s+(\w+)\s+is\s+([\w.]+)\s*;", re.I)
_PIN_ATTRIBUTE = re.compile(r"\battribute\s+(?:PACKAGE_PIN|LOC|IOSTANDARD)\s+of\b", re.I)
_ARCHITECTURE = re.compile(r"\barchitecture\s+\w+\s+of\s+(\w+)\s+is\b", re.I)
_INSTANCE = re.compile(
    r"\bend\s+(?:entity|component)\b[^;]*"
    r"|\bentity\s+(?:\w+\.)?(\w+)(?!\s+is\b)\b|\bcomponent\s+(\w+)"
    r"|:\s*(\w+)\s+(?:generic|port)\s+map\b",
    re.I,
)
_PORT = re.compile(
    r"\s*(?:signal\s+)?(?P<names>\w+(?:\s*,\s*\w+)*)\s*:"
    r"\s*(?:(?P<mode>inout|in|out|buffer|linkage)\s+)?"
    r"(?P<type>\w+(?:\.\w+)*)\s*(?P<rest>.*)",
    re.I | re.S,
)

_SCALARS = {"std_logic", "std_ulogic", "bit", "x01", "x01z", "ux01", "ux01z"}
_VECTORS = {
    "std_logic_vector", "std_ulogic_vector", "bit_vector",
    "unsigned", "signed", "u_unsigned", "u_signed",
}  # fmt: skip


def _strip_comments(text: str) -> str:
    return _COMMENT_OR_STRING.sub(
        lambda m: m.group() if m.group()[0] == '"' else re.sub(r"[^\n]", " ", m.group()),
        text,
    )


def _group_end(text: str, start: int) -> int:
    depth = 0
    for match in re.finditer(r"\"[^\"\n]*\"|'[()]'|[()]", text[start:]):
        depth += {"(": 1, ")": -1}.get(match.group(), 0)
        if depth == 0:
            return start + match.end()
    return len(text)


def _items(text: str, start: int, end: int) -> list[tuple[int, str]]:
    items, depth, begin = [], 0, start
    for match in re.finditer(r"\"[^\"\n]*\"|'[();]'|[();]", text[start:end]):
        depth += {"(": 1, ")": -1}.get(match.group(), 0)
        if match.group() == ";" and depth == 0:
            items.append((begin, text[begin : start + match.start()]))
            begin = start + match.end()
    items.append((begin, text[begin:end]))
    return [(pos, item) for pos, item in items if item.strip()]


def read_subtypes(text: str) -> dict[str, str]:
    """Plain aliases such as ``subtype sl is std_logic;``."""
    return {
        m.group(1).lower(): m.group(2).lower().split(".")[-1]
        for m in _SUBTYPE.finditer(_strip_comments(text))
    }


def _resolve(name: str, subtypes: dict[str, str]) -> str:
    name = name.lower().split(".")[-1]
    for _ in range(8):
        if name in _SCALARS or name in _VECTORS or name not in subtypes:
            break
        name = subtypes[name]
    return name


def _shape(port: Port, kind: str, rest: str, constants: Constants) -> None:
    rest = rest.split(":=")[0].strip()
    if kind in _SCALARS and not rest:
        return
    port.kind = "opaque"
    if kind not in _VECTORS or not rest.startswith("("):
        return
    inside = rest[1 : _group_end(rest, 0) - 1]
    match = re.fullmatch(r"(.*?)\b(?:downto|to)\b(.*)", inside, re.I | re.S)
    if match:
        try:
            left, right = (constants.integer(side) for side in match.groups())
        except Unknown:
            return
        make_vector(port, left, right)


def read(
    path: Path,
    text: str,
    subtypes: dict[str, str],
    params: dict[str, str] | None = None,
) -> SourceFile:
    text = _strip_comments(text)
    lines = Lines(text)
    source = SourceFile([], set())
    has_pin_attributes = bool(_PIN_ATTRIBUTE.search(text))
    for header in _ENTITY.finditer(text):
        module = Module(
            header.group(1),
            path,
            lines.line(header.start()),
            "vhdl",
            has_pin_attributes=has_pin_attributes,
        )
        source.modules.append(module)
        constants = Constants(vhdl=True, overrides=params)
        pos = header.end()
        while section := _SECTION.match(text, pos):
            start = section.end()
            pos = _group_end(text, start)
            for begin, item in _items(text, start + 1, pos - 1):
                match = _PORT.match(item)
                if not match:
                    continue
                names = [n.strip() for n in match.group("names").split(",")]
                if section.group(1).lower() == "generic":
                    default = match.group("rest").partition(":=")[2]
                    for name in names:
                        if default:
                            constants.define(name, default)
                    continue
                line = lines.line(begin + match.start("names"))
                kind = _resolve(match.group("type"), subtypes)
                for name in names:
                    port = Port(name, (match.group("mode") or "in").lower(), line)
                    _shape(port, kind, match.group("rest"), constants)
                    module.ports.append(port)
            pos = re.compile(r"\s*;?").match(text, pos).end()
    names = {m.name.lower(): m.name for m in source.modules}
    bodies = list(_ARCHITECTURE.finditer(text))
    for body, following in zip(bodies, [*bodies[1:], None]):
        owner = names.get(body.group(1).lower(), body.group(1))
        end = following.start() if following else len(text)
        for match in _INSTANCE.finditer(text, body.end(), end):
            source.instances.update((owner, g) for g in match.groups() if g)
    return source
