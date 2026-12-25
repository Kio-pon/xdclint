"""The checks, and the function that runs them."""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

from . import xdc
from .hdl import VERILOG_SUFFIXES, VHDL_SUFFIXES, Module, Port, find_top
from .xdc import Assignment, Constraints, Location, Pattern

ERROR, WARNING = "error", "warning"

RULES = {
    "syntax": (ERROR, "Tcl syntax error, or a port name with unmatched brackets"),
    "trailing-comment": (ERROR, "comment after a command without ';' before the '#'"),
    "unsupported-command": (WARNING, "Tcl command that Vivado rejects in an XDC file"),
    "unknown-port": (ERROR, "constraint on a port that the top module does not have"),
    "index-range": (ERROR, "constraint on a bit outside the declared range of the port"),
    "unpinned-port": (ERROR, "top-level port, or some of its bits, without a package pin"),
    "pin-conflict": (ERROR, "one package pin given to more than one port"),
    "pin-reassigned": (WARNING, "port given a second, different package pin"),
    "no-iostandard": (WARNING, "port with a package pin but no IOSTANDARD"),
}

_INDEXED = re.compile(r"([^\[]+)(?:\[(-?\d+)\])?(.*)", re.S)
# One half of a differential pair, such as clk_p, rxN[3] or sys_p_i. The groups
# are the text before the letter, the letter, and the text after it.
_PAIR = re.compile(
    r"(.*[^A-Za-z]|.*[a-z0-9](?=[PN])|)([pPnN])((?:_?(?:io|i|o|in|out|pad))?(?:\[.*)?)"
)
# Ports that the Zynq-7000 processing system block brings out. Its own
# constraints place them, so they never appear in the project's XDC.
_ZYNQ_PS = re.compile(r"(?:DDR|FIXED_IO)_\w+", re.I)


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str
    message: str
    path: Path
    line: int
    column: int = 1


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    # What was skipped and why.
    notes: list[str] = field(default_factory=list)
    top: Module | None = None

    @property
    def errors(self) -> int:
        return sum(f.severity == ERROR for f in self.findings)

    @property
    def warnings(self) -> int:
        return len(self.findings) - self.errors


def _partner(name: str) -> str | None:
    """The other half of a differential pair: clk_p gives clk_n."""
    match = _PAIR.fullmatch(name)
    if not match:
        return None
    swapped = {"p": "n", "n": "p", "P": "N", "N": "P"}[match.group(2)]
    return match.group(1) + swapped + match.group(3)


def _p_half(name: str) -> str | None:
    """The P half of the pair a name belongs to. Some board files pin only this one."""
    match = _PAIR.fullmatch(name)
    if not match:
        return None
    return name if match.group(2) in "pP" else _partner(name)


def _ranges(indexes: list[int]) -> str:
    """[0, 1, 2, 5] as '2:0, 5'."""
    spans: list[list[int]] = []
    for i in sorted(indexes):
        if spans and i == spans[-1][1] + 1:
            spans[-1][1] = i
        else:
            spans.append([i, i])
    return ", ".join(str(a) if a == b else f"{b}:{a}" for a, b in spans)


class _Checker:
    def __init__(self, constraints: Constraints, top: Module | None, ignored: tuple[str, ...]):
        self.constraints = constraints
        self.top = top
        self.ignored = ignored
        self.report = Report(top=top)
        self.ports = {p.name: p for p in top.ports} if top else {}
        self.bits = [bit for port in self.ports.values() for bit in port.bits()]
        if not top:
            # Without HDL, the names used in the XDC are all there is to go on.
            names = {p.text for p in constraints.references if not p.wild}
            self.bits = sorted(names)
        self._cache: dict[str, list[str]] = {}

    def add(self, rule: str, message: str, where: Location) -> None:
        self.report.findings.append(
            Finding(rule, RULES[rule][0], message, where.path, where.line, where.column)
        )

    def is_ignored(self, name: str) -> bool:
        base = name.split("[")[0]
        return any(fnmatchcase(name, g) or fnmatchcase(base, g) for g in self.ignored)

    def select(self, pattern: Pattern) -> list[str]:
        """The known port bits that a get_ports pattern selects."""
        if pattern.text not in self._cache:
            found = [b for b in self.bits if pattern.matches(b)]
            if self.top and not pattern.wild:
                # Bits of a struct or of a bus of unknown width: keep the name.
                port = self.ports.get(pattern.text.split("[")[0])
                if port and port.kind == "opaque" and "[" in pattern.text:
                    found = [pattern.text]
            self._cache[pattern.text] = found
        return self._cache[pattern.text]

    # -- checks ------------------------------------------------------------

    def run(self) -> Report:
        for problem in self.constraints.problems:
            self.add(problem.rule, problem.message, problem.where)
        if self.top:
            self.names()
        pins = self.pins()
        self.standards(pins)
        if self.top:
            self.unpinned(pins)
        return self.report

    def names(self) -> None:
        seen = set()
        for ref in self.constraints.references:
            key = (ref.text, ref.where.path, ref.where.line)
            if ref.quiet or key in seen or self.is_ignored(ref.text) or self.select(ref):
                continue
            seen.add(key)
            base, index, _ = _INDEXED.fullmatch(ref.text).groups()
            port = self.ports.get(base)
            if ref.wild:
                message = f"'{ref.text}' matches no port of '{self.top.name}'"
                self.add("unknown-port", message, ref.where)
            elif port is None:
                self.add("unknown-port", self._unknown(base), ref.where)
            elif port.kind == "scalar":
                message = f"'{ref.text}' does not exist: '{base}' is a single-bit port"
                self.add("index-range", message, ref.where)
            elif index is None or not port.has_index(int(index)):
                message = (
                    f"'{ref.text}' does not exist: '{base}' is declared [{port.left}:{port.right}]"
                )
                self.add("index-range", message, ref.where)

    def _unknown(self, name: str) -> str:
        message = f"top module '{self.top.name}' has no port '{name}'"
        if macro := self.top.skipped.get(name):
            return f"{message} unless `{macro} is defined (try --define {macro})"
        same = [p for p in self.ports if p.lower() == name.lower()]
        if same:
            return f"{message}; the port is '{same[0]}' and names are case-sensitive"
        # A port that has its own constraints is not what was meant.
        used = {r.text.split("[")[0] for r in self.constraints.references}
        close = difflib.get_close_matches(name, [p for p in self.ports if p not in used], 1, 0.75)
        return f"{message}; did you mean '{close[0]}'?" if close else message

    def pins(self) -> dict[str, Assignment]:
        """Check pin assignments and return the final pin of every port bit."""
        pin_of: dict[str, Assignment] = {}
        reassigned: set[tuple[str, Location]] = set()
        for item in self.constraints.pins:
            for bit in self.select(item.pattern):
                old = pin_of.get(bit)
                pin_of[bit] = item
                if not old or old.value == item.value or not item.value or not old.value:
                    continue
                if self.is_ignored(bit) or (bit, item.where) in reassigned:
                    continue
                reassigned.add((bit, item.where))
                message = (
                    f"'{bit}' is moved to pin {item.value}; "
                    f"it was given {old.value} at {self._at(old.where, item.where)}"
                )
                self.add("pin-reassigned", message, item.where)

        users: dict[str, list[str]] = {}
        for bit, item in pin_of.items():
            if item.value and not self.is_ignored(bit):
                users.setdefault(item.value, []).append(bit)
        for pin, bits in users.items():
            groups: dict[Location, list[str]] = {}
            for bit in bits:
                groups.setdefault(pin_of[bit].where, []).append(bit)
            first, *others = groups.items()
            if len(first[1]) > 1:
                names = self._list(first[1])
                message = f"pin {pin} is given to {len(first[1])} ports at once: {names}"
                self.add("pin-conflict", message, first[0])
            for where, names in others:
                message = (
                    f"pin {pin} is given to {self._list(names)}, but "
                    f"{self._list(first[1])} has it at {self._at(first[0], where)}"
                )
                self.add("pin-conflict", message, where)
        return pin_of

    @staticmethod
    def _at(there: Location, here: Location) -> str:
        return f"line {there.line}" if there.path == here.path else f"{there.path}:{there.line}"

    @staticmethod
    def _list(names: list[str]) -> str:
        shown = ", ".join(f"'{n}'" for n in names[:4])
        return shown + (f" and {len(names) - 4} more" if len(names) > 4 else "")

    def standards(self, pins: dict[str, Assignment]) -> None:
        if not pins:
            return
        if self.constraints.unread_standards:
            where = self.constraints.unread_standards[0]
            self.report.notes.append(
                f"no-iostandard was not checked: {where.path}:{where.line} may set "
                "IOSTANDARD in a way that is not evaluated"
            )
            return
        if self.top and self.top.has_pin_attributes:
            return
        have = {b for s in self.constraints.standards for b in self.select(s.pattern)}
        names = {b.split("[")[0] for b in self.bits}
        lacking: dict[str, list[str]] = {}
        for bit, item in pins.items():
            name = bit.split("[")[0]
            if not item.value or bit in have or self.is_ignored(bit):
                continue
            # Transceiver pins take no IOSTANDARD and always come in pairs. Some
            # board files pin only the P half, so without HDL accept that too.
            partner = _partner(name)
            if partner in names or (partner and not self.top and _p_half(name) == name):
                continue
            lacking.setdefault(name, []).append(bit)
        for bits in lacking.values():
            verb = "have a package pin" if len(bits) > 1 else "has a package pin"
            message = f"{self._list(bits)} {verb} but no IOSTANDARD"
            self.add("no-iostandard", message, pins[bits[0]].where)

    def unpinned(self, pins: dict[str, Assignment]) -> None:
        assert self.top
        notes = self.report.notes
        if self.top.has_pin_attributes:
            notes.append(
                f"unpinned-port and no-iostandard were not checked: {self.top.path} "
                "sets LOC, PACKAGE_PIN or IOSTANDARD attributes"
            )
            return
        if self.constraints.unread_pins:
            where = self.constraints.unread_pins[0]
            notes.append(
                f"unpinned-port was not checked: {where.path}:{where.line} may set "
                "pins in a way that is not evaluated"
            )
            return
        if not pins:
            notes.append("unpinned-port was not checked: no package pin is set on any port")
            return
        zynq = any(name.upper() == "FIXED_IO_MIO" for name in self.ports)
        for port in self.ports.values():
            if self.is_ignored(port.name) or (zynq and _ZYNQ_PS.fullmatch(port.name)):
                continue
            if port.kind == "opaque":
                missing = [] if self._touched(port, pins) else [port.name]
            else:
                missing = [b for b in port.bits() if b not in pins and _p_half(b) not in pins]
            if missing:
                where = Location(self.top.path, port.line, 1)
                self.add("unpinned-port", self._missing(port, missing), where)

    @staticmethod
    def _touched(port: Port, pins: dict[str, Assignment]) -> bool:
        return any(bit.split("[")[0] in (port.name, _p_half(port.name)) for bit in pins)

    def _missing(self, port: Port, missing: list[str]) -> str:
        if len(missing) == len(port.bits()):
            return f"port '{port.name}' has no package pin"
        indexes = [int(bit[len(port.name) + 1 : -1]) for bit in missing]
        plural = "bits" if len(indexes) > 1 else "bit"
        verb = "have" if len(indexes) > 1 else "has"
        return f"{plural} {_ranges(indexes)} of port '{port.name}' {verb} no package pin"


def check(
    xdc_files: Iterable[str | Path],
    hdl_files: Iterable[str | Path] = (),
    top: str | None = None,
    params: Mapping[str, str] | None = None,
    defines: Mapping[str, str] | None = None,
    ignore_ports: Iterable[str] = (),
    ignore_rules: Iterable[str] = (),
) -> Report:
    """Check XDC files, read in the given order, against the top-level module.

    Without ``hdl_files`` only the checks that need no port list are run.
    Raises :class:`xdclint.TopError` if the top module cannot be determined,
    ``ValueError`` for an unknown rule or file type, and ``OSError`` if a file
    cannot be read.
    """
    ignored = set(ignore_rules)
    if unknown := ignored - set(RULES):
        raise ValueError(f"unknown rule: {', '.join(sorted(unknown))}")
    sources = [Path(p) for p in hdl_files]
    for path in sources:
        if path.suffix.lower() not in VERILOG_SUFFIXES | VHDL_SUFFIXES:
            raise ValueError(f"not a Verilog or VHDL file: {path}")
    module = None
    if sources:
        module = find_top(sources, top, dict(params or {}), dict(defines or {}))
    constraints = xdc.read([Path(p) for p in xdc_files])
    report = _Checker(constraints, module, tuple(ignore_ports)).run()
    if not module:
        report.notes.append(
            "no HDL files were given, so ports were not checked against a top module"
        )
    report.findings = sorted(
        (f for f in set(report.findings) if f.rule not in ignored),
        key=lambda f: (str(f.path), f.line, f.column, f.rule, f.message),
    )
    return report
