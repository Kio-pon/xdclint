"""Compare the Tcl reader with a real Tcl interpreter."""

import shutil
import subprocess
from pathlib import Path

import pytest

from xdclint import xdc

ORACLE = Path(__file__).parent / "tclsh_oracle.tcl"

SOUND = r"""
# comment { with an open brace
set_property PACKAGE_PIN W5 [get_ports clk]; set_property LOC V1 [get_ports {a}]
set_property -dict { PACKAGE_PIN U1   IOSTANDARD LVCMOS33 } [get_ports { led[0] }]; # x
set_property -dict "PACKAGE_PIN U2 IOSTANDARD LVCMOS33" [get_ports led[1]] ;# y
set_property -dict [list PACKAGE_PIN U3 IOSTANDARD LVCMOS33] \
    [get_ports [list led[2]]]
set bank U
set port sw
set_property PACKAGE_PIN ${bank}4 [get_ports $port[3]]
set_property PACKAGE_PIN $bank[expr 2 * 3 - 1] [get_ports "x y"]
# a comment that goes on \
set_property PACKAGE_PIN Z9 [get_ports commented_out]
set_property IOSTANDARD LVCMOS33 [get_ports {led[*]}]
set_property PACKAGE_PIN "U6" [get_ports {
    several
    lines
}]
"""

pytestmark = pytest.mark.skipif(not shutil.which("tclsh"), reason="tclsh is not installed")


def both(path):
    done = subprocess.run(["tclsh", ORACLE, path], capture_output=True, text=True, check=True)
    theirs = [tuple(line.split("\t")) for line in done.stdout.splitlines()]
    ours = xdc.read([path])
    return theirs, [(a.value, a.pattern.text) for a in ours.pins], ours.problems


def test_same_assignments(tmp_path, examples):
    path = tmp_path / "sound.xdc"
    path.write_text(SOUND)
    for file in (path, examples / "blink_good.xdc"):
        theirs, ours, problems = both(file)
        assert ours == theirs
        assert len(ours) >= 10
        assert problems == []


@pytest.mark.parametrize(
    "text",
    [
        "set_property LOC A1 [get_ports {a]",
        "set_property LOC A1 [get_ports {a}",
        "set_property LOC A1 [get_ports {a}}]",
        'set_property LOC "A1 [get_ports {a}]',
        'set_property LOC "A1"x [get_ports {a}]',
    ],
)
def test_same_syntax_errors(tmp_path, text):
    path = tmp_path / "broken.xdc"
    path.write_text(text + "\n")
    theirs, _, problems = both(path)
    assert theirs[-1][0] == "ERROR"
    assert [p.rule for p in problems] == ["syntax"]
