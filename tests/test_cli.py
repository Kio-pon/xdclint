import json
import subprocess
import sys

import pytest

from xdclint import RULES
from xdclint.cli import main


def test_examples(examples, capsys):
    assert main([str(examples / "blink.sv"), str(examples / "blink_good.xdc")]) == 0
    assert capsys.readouterr().out == "0 errors, 0 warnings in 'blink'\n"
    assert main([str(examples / "blink.sv"), str(examples / "blink_bad.xdc")]) == 1
    assert capsys.readouterr().out.endswith("8 errors, 1 warning in 'blink'\n")


def test_json(examples, capsys):
    main(["--format", "json", str(examples / "blink.sv"), str(examples / "blink_bad.xdc")])
    document = json.loads(capsys.readouterr().out)
    assert (document["top"], document["errors"], document["warnings"]) == ("blink", 8, 1)
    assert document["findings"][3] == {
        "rule": "unknown-port",
        "severity": "error",
        "message": "top module 'blink' has no port 'Clk'; "
        "the port is 'clk' and names are case-sensitive",
        "file": (examples / "blink_bad.xdc").as_posix(),
        "line": 2,
        "column": 68,
    }


def test_github_annotations(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a,b.xdc").write_text("set_property LOC A1 [get_ports {x[0}]\n")
    assert main(["--format", "github", "a,b.xdc"]) == 1
    assert (
        "::error file=a%2Cb.xdc,line=1,col=32,title=xdclint syntax::malformed port name 'x[0'"
        in capsys.readouterr().out
    )
    assert main(["--format", "github", "missing.xdc"]) == 2
    assert capsys.readouterr().out == "::error title=xdclint::no such file: missing.xdc\n"


def test_directory_and_overrides(tmp_path, capsys):
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "top.v").write_text(
        "module top #(parameter N = 2) (output [N-1:0] q);\nendmodule\n"
        "module other (input a);\nendmodule\n"
    )
    (tmp_path / "top.xdc").write_text(
        "set_property -dict {PACKAGE_PIN A1 IOSTANDARD LVCMOS33} [get_ports q[0]]\n"
    )
    assert main([str(tmp_path)]) == 2
    assert "pass --top NAME" in capsys.readouterr().err
    assert main([str(tmp_path), "--top", "top"]) == 1
    assert main([str(tmp_path), "--top", "top", "--param", "N=1"]) == 0


def test_generated_directories_are_skipped(tmp_path, capsys):
    good = "set_property -dict {PACKAGE_PIN A1 IOSTANDARD LVCMOS33} [get_ports a]\n"
    (tmp_path / "top.xdc").write_text(good)
    for name in ("proj.runs", "proj.gen", ".backup"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "copy.xdc").write_text(good.replace("get_ports a", "get_ports b"))
    assert main([str(tmp_path)]) == 0
    assert "0 errors, 0 warnings" in capsys.readouterr().out


def test_strict(tmp_path):
    (tmp_path / "a.xdc").write_text("set_property PACKAGE_PIN A1 [get_ports a]\n")
    assert main([str(tmp_path / "a.xdc")]) == 0
    assert main([str(tmp_path / "a.xdc"), "--strict"]) == 1


@pytest.mark.parametrize(
    "arguments, message",
    [
        ([], "give at least one XDC file"),
        (["missing.xdc"], "no such file: missing.xdc"),
        (["notes.txt"], "not an XDC, Verilog or VHDL file"),
        (["top.v"], "no XDC file was given"),
        (["a.xdc", "--top", "top"], "--top was given, but no HDL file"),
        (["a.xdc", "top.v", "--top", "nope"], "top module 'nope' was not found"),
        (["a.xdc", "--ignore", "nope"], "unknown rule: nope"),
        (["a.xdc", "--param", "N"], "expected NAME=VALUE"),
    ],
)
def test_usage_errors(tmp_path, monkeypatch, capsys, arguments, message):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.xdc").write_text("")
    (tmp_path / "notes.txt").write_text("")
    (tmp_path / "top.v").write_text("module top(input a); endmodule")
    try:
        status = main(arguments)
    except SystemExit as err:
        status = err.code
    assert status == 2
    assert message in capsys.readouterr().err


def test_rules_and_module_entry_point(capsys):
    assert main(["--rules"]) == 0
    listed = capsys.readouterr().out
    assert all(rule in listed for rule in RULES)
    done = subprocess.run(
        [sys.executable, "-m", "xdclint", "--version"], capture_output=True, text=True
    )
    assert done.returncode == 0 and done.stdout.startswith("xdclint ")
