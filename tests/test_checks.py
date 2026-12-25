import pytest
from conftest import rules

TOP = """
module top (
    input  logic       clk,
    input  logic [1:0] btn,
    output logic [3:0] led
);
endmodule
"""


def pin(name, where, standard="LVCMOS33"):
    extra = f" IOSTANDARD {standard}" if standard else ""
    return f"set_property -dict {{PACKAGE_PIN {where}{extra}}} [get_ports {{{name}}}]\n"


GOOD = (
    pin("clk", "W5")
    + "".join(pin(f"btn[{i}]", f"U{i}") for i in range(2))
    + "".join(pin(f"led[{i}]", f"V{i}") for i in range(4))
)


def messages(report):
    return [f.message for f in report.findings]


def test_clean(lint):
    report = lint(GOOD, TOP)
    assert (report.findings, report.notes, report.top.name) == ([], [], "top")


@pytest.mark.parametrize(
    "text",
    [
        "set_property PACKAGE_PIN W5 [get_ports clk]\n"
        "set_property IOSTANDARD LVCMOS33 [get_ports clk]\n",
        "set_property package_pin w5 [get_ports {clk}];"
        "set_property iostandard LVCMOS33 [get_ports c*]\n",
        'set_property -dict "LOC W5 IOSTANDARD LVCMOS33" [get_ports "clk"]\n',
        "set_property -dict [list PACKAGE_PIN W5 IOSTANDARD LVCMOS33] [get_ports [list clk]] ;#\n",
        "set p W5\nset io [get_ports clk]\n"
        "set_property PACKAGE_PIN $p $io\nset_property IOSTANDARD LVCMOS33 $io\n",
        "set_property -quiet PACKAGE_PIN W[expr 2 + 3] [get_ports -quiet clk]\n"
        "set_property IOSTANDARD LVCMOS33 [get_ports]\n",
    ],
)
def test_spellings_of_the_same_constraint(lint, text):
    assert lint(GOOD.replace(pin("clk", "W5"), text), TOP).findings == []


def test_unknown_port(lint):
    report = lint(GOOD.replace("{clk}", "{clock}"), TOP)
    assert messages(report) == [
        "top module 'top' has no port 'clock'; did you mean 'clk'?",
        "port 'clk' has no package pin",
    ]
    assert (report.findings[0].line, report.findings[0].column) == (1, 68)


def test_no_suggestion_if_the_similar_port_has_its_own_constraint(lint):
    report = lint(GOOD + "create_clock -period 10 [get_ports clock]\n", TOP)
    assert messages(report) == ["top module 'top' has no port 'clock'"]


def test_unknown_port_case(lint):
    [message] = messages(lint(GOOD + "set_false_path -to [get_ports LED[0]]\n", TOP))
    assert message.endswith("the port is 'led' and names are case-sensitive")


def test_unknown_port_behind_a_macro(lint):
    hdl = "module top (\n`ifdef RST\ninput rst_n,\n`endif\ninput clk);\nendmodule\n"
    xdc = pin("clk", "W5") + pin("rst_n", "U1")
    [message] = messages(lint(xdc, hdl))
    assert "unless `RST is defined" in message
    assert lint(xdc, hdl, defines={"RST": ""}).findings == []


def test_unmatched_wildcard_and_quiet(lint):
    text = "set_false_path -to [get_ports {dbg_*}]\nset_false_path -to [get_ports -quiet {dbg}]\n"
    assert messages(lint(GOOD + text, TOP)) == ["'dbg_*' matches no port of 'top'"]


def test_index_range(lint):
    text = pin("led[4]", "V4") + pin("clk[0]", "V5")
    assert messages(lint(GOOD + text, TOP)) == [
        "'led[4]' does not exist: 'led' is declared [3:0]",
        "'clk[0]' does not exist: 'clk' is a single-bit port",
    ]


def test_unpinned_port_and_bits(lint):
    text = GOOD.replace(pin("clk", "W5"), "").replace(pin("led[1]", "V1"), "")
    report = lint(text.replace(pin("led[2]", "V2"), "").replace(pin("btn[0]", "U0"), ""), TOP)
    assert messages(report) == [
        "port 'clk' has no package pin",
        "bit 0 of port 'btn' has no package pin",
        "bits 2:1 of port 'led' have no package pin",
    ]
    assert [f.line for f in report.findings] == [3, 4, 5]


def test_unpinned_port_needs_at_least_one_pin(lint):
    report = lint("create_clock -period 10 [get_ports clk]\n", TOP)
    assert report.findings == []
    assert report.notes == ["unpinned-port was not checked: no package pin is set on any port"]


def test_n_half_of_a_pair_may_be_left_out(lint):
    hdl = "module top (input ck_p, ck_n, input [1:0] rxP, rxN, output led_n);\nendmodule"
    xdc = pin("ck_p", "A1", "LVDS") + pin("rxP[0]", "B1", "") + pin("rxP[1]", "B2", "")
    assert messages(lint(xdc, hdl)) == ["port 'led_n' has no package pin"]
    # The other way around does not work: the P half has to be placed.
    assert rules(lint(pin("ck_n", "A2") + pin("led_n", "C1"), hdl)) == ["unpinned-port"] * 3


def test_zynq_processing_system_ports(lint):
    hdl = "module top (inout [14:0] DDR_addr, inout [53:0] FIXED_IO_mio, output led);\nendmodule"
    assert lint(pin("led", "A1"), hdl).findings == []
    assert rules(lint(pin("led", "A1"), hdl.replace("FIXED_IO_mio", "mio"))) == [
        "unpinned-port",
        "unpinned-port",
    ]


def test_opaque_ports_match_by_name(lint):
    hdl = "module top (inout pkg::io_t pads, input [pkg::N-1:0] a, input pkg::t b);\nendmodule"
    report = lint(pin("pads[scl]", "A1") + pin("a[40]", "A2"), hdl)
    assert messages(report) == ["port 'b' has no package pin"]


def test_pin_conflict(lint):
    [message] = messages(lint(GOOD.replace("V1 ", "V0 "), TOP))
    assert message == "pin V0 is given to 'led[1]', but 'led[0]' has it at line 4"


def test_pin_conflict_in_one_command(lint):
    text = "set_property -dict {PACKAGE_PIN W5 IOSTANDARD LVCMOS33} [get_ports led]\n"
    assert lint(text).findings == []  # without HDL, 'led' could be a single bit
    [finding] = lint(text + pin("clk", "A1"), TOP, ignore_ports=["btn"]).findings
    assert finding.message == (
        "pin W5 is given to 4 ports at once: 'led[3]', 'led[2]', 'led[1]', 'led[0]'"
    )


def test_pin_conflict_between_files_without_hdl(lint):
    report = lint([pin("a", "A1") + pin("b", "A2"), pin("c", "a1")])
    assert rules(report) == ["pin-conflict"]
    assert "pins0.xdc:1" in report.findings[0].message
    assert report.findings[0].path.name == "pins1.xdc"


def test_last_pin_wins(lint):
    report = lint(GOOD + pin("clk", "E3") + pin("led[0]", "W5"), TOP)
    assert messages(report) == [
        "'clk' is moved to pin E3; it was given W5 at line 1",
        "'led[0]' is moved to pin W5; it was given V0 at line 4",
    ]
    assert report.errors == 0 and report.warnings == 2
    assert lint(GOOD + GOOD, TOP).findings == []


def test_no_iostandard(lint):
    text = GOOD.replace("U0 IOSTANDARD LVCMOS33", "U0").replace("U1 IOSTANDARD LVCMOS33", "U1")
    report = lint(text, TOP)
    assert messages(report) == ["'btn[0]', 'btn[1]' have a package pin but no IOSTANDARD"]
    assert report.findings[0].severity == "warning"


def test_no_iostandard_without_hdl_skips_transceivers(lint):
    text = pin("tx_p[0]", "A1", "") + pin("dp", "A2", "")
    assert messages(lint(text)) == ["'dp' has a package pin but no IOSTANDARD"]


@pytest.mark.parametrize(
    "command",
    [
        "set_property IOSTANDARD LVCMOS33 [get_ports -of_objects [get_iobanks 34]]",
        "set_property IOSTANDARD LVCMOS33 [get_ports -filter {NAME =~ clk}]",
        "set_property IOSTANDARD LVCMOS33 [all_inputs]",
        "set_property IOSTANDARD LVCMOS33 $undefined",
        "set_property -dict $undefined [get_ports clk]",
    ],
)
def test_iostandard_set_in_a_way_that_is_not_evaluated(lint, command):
    report = lint(GOOD.replace("W5 IOSTANDARD LVCMOS33", "W5") + command, TOP)
    assert report.findings == []
    assert report.notes[0].startswith("no-iostandard was not checked: ")


def test_pins_set_in_a_loop(lint):
    text = pin("clk", "W5") + (
        "foreach i {0 1} { set_property PACKAGE_PIN U$i [get_ports btn[$i]] }\n"
    )
    report = lint(text, TOP)
    assert messages(report) == [
        "'foreach' is not accepted in an XDC file; move it to a .tcl constraints file"
    ]
    assert len(report.notes) == 2


def test_attributes_in_the_source(lint):
    hdl = '(* PACKAGE_PIN = "W5" *) module top (input clk, input a);\nendmodule'
    report = lint(pin("a", "A1", ""), hdl)
    assert report.findings == []
    assert "sets LOC, PACKAGE_PIN or IOSTANDARD attributes" in report.notes[0]


@pytest.mark.parametrize(
    "line, message",
    [
        ("set_property PACKAGE_PIN V9 [get_ports {led[0}]", "malformed port name 'led[0'"),
        ("set_property PACKAGE_PIN V9 [get_ports {led[0]]", "missing closing brace"),
        ("set_property PACKAGE_PIN V9 [get_ports {led[0]}", "missing closing bracket"),
        ("set_property PACKAGE_PIN V9 [get_ports {led[0]}}]", "extra characters after"),
        ("set_property PACKAGE_PIN V0 [get_ports led[0] led[1]]", "get_ports takes one list"),
        ("set_property -dict {PACKAGE_PIN} [get_ports led[0]]", "the -dict argument needs"),
    ],
)
def test_syntax(lint, line, message):
    report = lint(GOOD + line + "\n", TOP)
    assert rules(report) == ["syntax"]
    assert report.findings[0].message.startswith(message)
    assert report.findings[0].line == 8


@pytest.mark.parametrize("gap", [" ", ""])
def test_trailing_comment(lint, gap):
    text = GOOD.replace("[get_ports {clk}]", "[get_ports {clk}]" + gap + "# 100 MHz")
    assert rules(lint(text, TOP)) == ["trailing-comment"]


def test_ignore(lint):
    text = GOOD.replace(pin("clk", "W5"), "") + pin("spare", "W9")
    assert rules(lint(text, TOP)) == ["unknown-port", "unpinned-port"]
    assert rules(lint(text, TOP, ignore_rules=["unknown-port"])) == ["unpinned-port"]
    assert rules(lint(text, TOP, ignore_ports=["sp*", "clk"])) == []
    with pytest.raises(ValueError, match="unknown rule: nope"):
        lint(text, TOP, ignore_rules=["nope"])


def test_vhdl_top(lint):
    hdl = """
        entity top is port (Clk : in std_logic; led : out std_logic_vector(1 downto 0));
        end top;
    """
    text = pin("Clk", "W5") + pin("led[0]", "V0") + pin("LED[1]", "V1")
    assert rules(lint(text, hdl, ".vhd")) == ["unknown-port", "unpinned-port"]
