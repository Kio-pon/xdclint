"""Ports of a top-level module or entity, read from Verilog and VHDL files."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from pathlib import Path

VERILOG_SUFFIXES = {".v", ".sv", ".vh", ".svh"}
VHDL_SUFFIXES = {".vhd", ".vhdl"}

# A wider port than any package has pins is treated as unknown.
MAX_BITS = 8192


@dataclass
class Port:
    name: str
    direction: str
    line: int
    # "scalar", "vector" (left and right are known) or "opaque": a struct,
    # interface, record, or a range that could not be evaluated.
    kind: str = "scalar"
    left: int = 0
    right: int = 0

    def bits(self) -> list[str]:
        if self.kind != "vector":
            return [self.name]
        step = 1 if self.right >= self.left else -1
        return [f"{self.name}[{i}]" for i in range(self.left, self.right + step, step)]

    def has_index(self, index: int) -> bool:
        low, high = sorted((self.left, self.right))
        return low <= index <= high


@dataclass
class Module:
    name: str
    path: Path
    line: int
    language: str
    ports: list[Port] = field(default_factory=list)
    # The source sets pins or I/O standards with HDL attributes.
    has_pin_attributes: bool = False
    # Verilog ports in an inactive `ifdef, with the macro that enables them.
    skipped: dict[str, str] = field(default_factory=dict)


@dataclass
class SourceFile:
    modules: list[Module]
    # Pairs of a module or entity and the name of one that it instantiates.
    instances: set[tuple[str, str]]


class TopError(Exception):
    """The top-level module could not be determined."""


class Lines:
    """Turns positions in a text into line and column numbers."""

    def __init__(self, text: str):
        self._ends = [i for i, char in enumerate(text) if char == "\n"]

    def line(self, pos: int) -> int:
        return bisect_left(self._ends, pos) + 1

    def column(self, pos: int) -> int:
        before = bisect_left(self._ends, pos)
        return pos - (self._ends[before - 1] if before else -1)


def make_vector(port: Port, left: int, right: int) -> None:
    if abs(left - right) >= MAX_BITS:
        port.kind = "opaque"
    else:
        port.kind, port.left, port.right = "vector", left, right


def read_text(path: Path) -> str:
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def find_top(
    paths: list[Path],
    name: str | None = None,
    params: dict[str, str] | None = None,
    defines: dict[str, str] | None = None,
) -> Module:
    """Read the files and return the top-level module.

    Without a name, the top is the only module with ports that no other module
    in the given files instantiates. Test benches, which have no ports, do not
    count.
    """
    from . import verilog, vhdl

    subtypes: dict[str, str] = {}
    vhdl_texts = {p: read_text(p) for p in paths if p.suffix.lower() in VHDL_SUFFIXES}
    for text in vhdl_texts.values():
        subtypes.update(vhdl.read_subtypes(text))

    modules: list[Module] = []
    instances: set[tuple[str, str]] = set()
    for path in paths:
        if path in vhdl_texts:
            source = vhdl.read(path, vhdl_texts[path], subtypes, params)
        else:
            source = verilog.read(path, read_text(path), params, defines)
        modules += source.modules
        instances |= source.instances

    def same(module: Module, other: str) -> bool:
        if module.language == "vhdl":
            return module.name.lower() == other.lower()
        return module.name == other

    if name is not None:
        found = [m for m in modules if same(m, name)]
        if not found:
            known = ", ".join(sorted({m.name for m in modules})[:10]) or "none"
            raise TopError(f"top module '{name}' was not found (modules read: {known})")
    else:
        benches = {m.name for m in modules if not m.ports}
        instantiated = {name for owner, name in instances if owner not in benches}
        lowered = {n.lower() for n in instantiated}
        found = [
            m
            for m in modules
            if m.ports
            and m.name not in instantiated
            and not (m.language == "vhdl" and m.name.lower() in lowered)
        ]
        if not found:
            raise TopError("no top-level module with ports was found in the HDL files")
    if len(found) > 1:
        listed = "\n".join(f"  {m.name}  ({m.path}:{m.line})" for m in found[:10])
        more = f"\n  and {len(found) - 10} more" if len(found) > 10 else ""
        fix = "pass --top NAME" if name is None else "pass only one of these files"
        raise TopError(f"more than one possible top module, {fix}:\n{listed}{more}")
    return found[0]
