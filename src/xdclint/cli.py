"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .checks import RULES, Report, check
from .hdl import VERILOG_SUFFIXES, VHDL_SUFFIXES, TopError

HDL_SUFFIXES = VERILOG_SUFFIXES | VHDL_SUFFIXES
# Directories that Vivado writes next to a project. They hold copies and the
# constraints of IP cores.
GENERATED = {".cache", ".gen", ".hw", ".ip_user_files", ".runs", ".sim"}

EPILOG = """\
exit status:
  0  no errors (warnings are allowed unless --strict is given)
  1  at least one error
  2  the check could not run: bad arguments, unreadable file, unclear top module
"""


def _pair(text: str) -> tuple[str, str]:
    name, equals, value = text.partition("=")
    if not name or not equals:
        raise argparse.ArgumentTypeError(f"expected NAME=VALUE, got '{text}'")
    return name, value


def _define(text: str) -> tuple[str, str]:
    name, _, value = text.partition("=")
    if not name:
        raise argparse.ArgumentTypeError(f"expected NAME or NAME=VALUE, got '{text}'")
    return name, value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xdclint",
        description="Check Vivado XDC pin constraints against the top-level HDL module.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        metavar="PATH",
        help=".xdc, .v, .sv, .vh, .svh, .vhd and .vhdl files, or directories to search",
    )
    parser.add_argument("-t", "--top", metavar="NAME", help="top-level module or entity")
    parser.add_argument(
        "-p", "--param", action="append", default=[], type=_pair, metavar="NAME=VALUE",
        help="override a parameter or generic of the top module",
    )  # fmt: skip
    parser.add_argument(
        "-D", "--define", action="append", default=[], type=_define, metavar="NAME[=VALUE]",
        help="define a Verilog macro",
    )  # fmt: skip
    parser.add_argument(
        "--ignore", action="append", default=[], metavar="RULE", help="turn a rule off"
    )
    parser.add_argument(
        "--ignore-port", action="append", default=[], metavar="GLOB",
        help="skip ports whose name matches, for example 'ddr3_*'",
    )  # fmt: skip
    parser.add_argument("--strict", action="store_true", help="exit with 1 on warnings too")
    parser.add_argument(
        "--format", choices=("text", "json", "github"), default="text", help="output format"
    )
    parser.add_argument("--rules", action="store_true", help="list the rules and exit")
    parser.add_argument("--version", action="version", version=f"xdclint {__version__}")
    return parser


def _search(directory: Path) -> list[Path]:
    """Files below a directory, without hidden and generated directories."""
    found = []
    for path in sorted(directory.rglob("*")):
        parents = path.relative_to(directory).parts[:-1]
        if any(p.startswith(".") or Path(p).suffix in GENERATED for p in parents):
            continue
        if path.is_file():
            found.append(path)
    return found


def _collect(paths: list[Path]) -> tuple[list[Path], list[Path]]:
    """Split the arguments into XDC and HDL files, searching directories."""
    xdc_files: list[Path] = []
    hdl_files: list[Path] = []
    for path in paths:
        if path.is_dir():
            found = _search(path)
            xdc_files += [p for p in found if p.suffix.lower() == ".xdc"]
            hdl_files += [p for p in found if p.suffix.lower() in HDL_SUFFIXES]
        elif not path.exists():
            raise ValueError(f"no such file: {path}")
        elif path.suffix.lower() == ".xdc":
            xdc_files.append(path)
        elif path.suffix.lower() in HDL_SUFFIXES:
            hdl_files.append(path)
        else:
            raise ValueError(f"not an XDC, Verilog or VHDL file: {path}")
    if not xdc_files:
        raise ValueError("no XDC file was given")
    return list(dict.fromkeys(xdc_files)), list(dict.fromkeys(hdl_files))


def _escape(text: str, is_property: bool = False) -> str:
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if is_property else text


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _print(report: Report, style: str) -> None:
    if style == "json":
        document = {
            "top": report.top.name if report.top else None,
            "errors": report.errors,
            "warnings": report.warnings,
            "notes": report.notes,
            "findings": [
                {
                    "rule": f.rule,
                    "severity": f.severity,
                    "message": f.message,
                    "file": f.path.as_posix(),
                    "line": f.line,
                    "column": f.column,
                }
                for f in report.findings
            ],
        }
        print(json.dumps(document, indent=2))
        return
    for f in report.findings:
        print(f"{f.path}:{f.line}:{f.column}: {f.severity}: {f.message} [{f.rule}]")
        if style == "github":
            place = f"file={_escape(f.path.as_posix(), True)},line={f.line},col={f.column}"
            title = _escape(f"xdclint {f.rule}", True)
            print(f"::{f.severity} {place},title={title}::{_escape(f.message)}")
    for note in report.notes:
        print(f"note: {note}")
    checked = f" in '{report.top.name}'" if report.top else ""
    print(f"{_count(report.errors, 'error')}, {_count(report.warnings, 'warning')}{checked}")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.rules:
        for rule, (severity, description) in RULES.items():
            print(f"{rule:20} {severity:8} {description}")
        return 0
    if not args.paths:
        parser.error("give at least one XDC file")
    try:
        xdc_files, hdl_files = _collect(args.paths)
        if args.top and not hdl_files:
            raise ValueError("--top was given, but no HDL file")
        report = check(
            xdc_files,
            hdl_files,
            top=args.top,
            params=dict(args.param),
            defines=dict(args.define),
            ignore_ports=args.ignore_port,
            ignore_rules=args.ignore,
        )
    except (TopError, ValueError, OSError) as err:
        print(f"xdclint: {err}", file=sys.stderr)
        if args.format == "github":
            print(f"::error title=xdclint::{_escape(str(err))}")
        return 2
    _print(report, args.format)
    return int(report.errors > 0 or (args.strict and report.warnings > 0))
