import pytest

from xdclint.hdl import TopError, find_top


@pytest.fixture
def top(tmp_path):
    def run(text, suffix=".sv", name=None, **options):
        path = tmp_path / f"top{suffix}"
        path.write_text(text, encoding="utf-8")
        return find_top([path], name, **options)

    return run


def shape(module):
    return [
        (p.name, p.direction, f"{p.left}:{p.right}" if p.kind == "vector" else p.kind)
        for p in module.ports
    ]


def test_ansi_header(top):
    module = top("""
        module m import pkg::*; #(parameter int W = 8, localparam H = W/2) (
            input wire clk, rst,            // two names, one declaration
            (* mark_debug = "true" *) input logic signed [W-1:0] a, b,
            output reg [0:H-1] c = '0,
            inout tri [3:0] d,
            output e
        );
        endmodule
    """)
    assert shape(module) == [
        ("clk", "input", "scalar"),
        ("rst", "input", "scalar"),
        ("a", "input", "7:0"),
        ("b", "input", "7:0"),
        ("c", "output", "0:3"),
        ("d", "inout", "3:0"),
        ("e", "output", "scalar"),
    ]
    assert [p.line for p in module.ports] == [3, 3, 4, 4, 5, 6, 7]


def test_verilog_1995_header(top):
    module = top(
        """
        module m (clk, q, d);
            parameter W = 4;
            input clk;
            output [W-1:0] q;
            reg [W-1:0] q;
            input [W-1:0] d;
            function f; input not_a_port; f = not_a_port; endfunction
        endmodule
        """,
        ".v",
    )
    assert shape(module) == [
        ("clk", "input", "scalar"),
        ("q", "output", "3:0"),
        ("d", "input", "3:0"),
    ]


def test_types_that_are_not_understood_are_opaque(top):
    module = top("""
        module m (
            input pkg::t s, axi_if.master bus, input logic [3:0][7:0] two,
            input logic unpacked [4], input [pkg::W-1:0] wide, input logic last
        );
        endmodule
    """)
    assert [kind for _, _, kind in shape(module)] == ["opaque"] * 5 + ["scalar"]


def test_conditional_ports(top):
    text = """
        `define A
        `define W 6
        module m (
        `ifdef A
            input a,
        `elsif B
            input b,
        `else
            input c,
        `endif
        `ifndef B
            input [`W-1:0] d,
        `endif
            input e);
        endmodule
    """
    assert [p.name for p in top(text).ports] == ["a", "d", "e"]
    text = text.replace("`define A", "")
    assert [p.name for p in top(text, defines={"B": ""}).ports] == ["b", "e"]
    assert [p.name for p in top(text).ports] == ["c", "d", "e"]


def test_macros_from_an_include_file(top, tmp_path):
    (tmp_path / "config.vh").write_text("`define LEDS 5 // comment\n")
    module = top('`include "config.vh"\nmodule m(output [`LEDS-1:0] led); endmodule')
    assert shape(module) == [("led", "output", "4:0")]


def test_parameter_override(top):
    text = "module m #(parameter W = 2) (input [W-1:0] a); endmodule"
    assert shape(top(text, params={"W": "5"})) == [("a", "input", "4:0")]


def test_vhdl_entity(top):
    module = top(
        """
        library ieee; use ieee.std_logic_1164.all;
        package p is subtype sl is std_logic; subtype slv is std_logic_vector; end package;
        entity Top is
          generic (WIDTH : positive := 8; NAME : string := "a;b(");
          port (
            clk, rst : in  std_logic;             -- comment with ) and ;
            led      : out std_logic_vector(WIDTH-1 downto 0) := (others => '0');
            up       : in  unsigned(0 to 3);
            alias1   : inout sl;
            alias2   : in slv(1 downto 0);
            rec      : in work.p.some_record;
            free     : in std_logic_vector(work.p.N downto 0);
            no_mode  : std_ulogic
          );
        end entity Top;
        architecture rtl of Top is begin end architecture;
        """,
        ".vhd",
    )
    assert module.name == "Top"
    assert shape(module) == [
        ("clk", "in", "scalar"),
        ("rst", "in", "scalar"),
        ("led", "out", "7:0"),
        ("up", "in", "0:3"),
        ("alias1", "inout", "scalar"),
        ("alias2", "in", "1:0"),
        ("rec", "in", "opaque"),
        ("free", "in", "opaque"),
        ("no_mode", "in", "scalar"),
    ]


def test_the_module_nobody_instantiates_is_the_top(top):
    text = """
        module tb; board b (); endmodule
        module child (input a); endmodule
        module board (input clk); child #(.X(1)) c (.a(clk)); endmodule
    """
    assert top(text).name == "board"  # used only by a test bench, which has no ports
    assert top(text, name="child").name == "child"


def test_vhdl_instances(top):
    text = """
        entity leaf is port (a : in bit); end leaf;
        entity other is port (a : in bit); end other;
        entity root is port (a : in bit); end entity root;
        architecture x of root is begin
          u1 : entity work.LEAF port map (a);
          u2 : other port map (a);
        end x;
        entity bench is end entity;
        architecture x of Bench is begin
          dut : entity work.root port map (a);
        end x;
    """
    assert top(text, ".vhd").name == "root"
    assert top(text, ".vhd", name="ROOT").name == "root"


def test_unclear_tops(top):
    with pytest.raises(TopError, match="more than one possible top module, pass --top"):
        top("module a(input x); endmodule module b(input x); endmodule")
    with pytest.raises(TopError, match=r"'c' was not found \(modules read: a, b\)"):
        top("module a(input x); endmodule module b(input x); endmodule", name="c")
    with pytest.raises(TopError, match="no top-level module"):
        top("")


def test_unclosed_header_does_not_crash(top):
    assert [p.name for p in top("module m (input a, input [3:0").ports][:1] == ["a"]


def test_old_encodings_and_line_ends(tmp_path):
    path = tmp_path / "top.v"
    path.write_bytes(b"\xef\xbb\xbfmodule m (\r\ninput a, // caf\xe9\r\ninput b);\r\nendmodule\r\n")
    module = find_top([path])
    assert [(p.name, p.line) for p in module.ports] == [("a", 2), ("b", 3)]
