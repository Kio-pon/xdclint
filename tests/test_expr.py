import pytest

from xdclint.expr import Constants, Unknown


@pytest.mark.parametrize(
    "text, value",
    [
        ("7", 7),
        ("2 + 3 * 4", 14),
        ("(2 + 3) * 4", 20),
        ("10 - 3 - 2", 5),
        ("-7 / 2", -3),
        ("-7 % 3", -1),
        ("2 ** 3", 8),
        ("1 << 4", 16),
        ("8'hFF", 255),
        ("4'b1_010", 10),
        ("'d12", 12),
        ("1_000", 1000),
        ("$clog2(1)", 0),
        ("$clog2(8)", 3),
        ("$clog2(9) - 1", 3),
        ("W > 4 ? W - 1 : 3", 7),
        ("W < 4 ? 1 : W == 8 ? 5 : 6", 5),
        ('MODE == "FAST" ? 2 : 1', 2),
        ("!0 && ~0", 1),
        ("`WIDTH - 1", 11),
    ],
)
def test_verilog(text, value):
    constants = Constants()
    constants.define("W", "2 * 4")
    constants.define("MODE", '"FAST"')
    constants.define("`WIDTH", "12")
    assert constants.integer(text) == value


@pytest.mark.parametrize(
    "text, value",
    [
        ("WIDTH - 1", 7),
        ("2**width - 1", 255),
        ("-2**2", -4),
        ("17 mod 5", 2),
        ("16#FF#", 255),
        ("7 / 2", 3),
        ("-7 rem 3", -1),
    ],
)
def test_vhdl(text, value):
    constants = Constants(vhdl=True)
    constants.define("Width", "8")
    assert constants.integer(text) == value


@pytest.mark.parametrize(
    "text",
    [
        "",
        "MISSING",
        "f(3)",
        "1 / 0",
        "1 +",
        "(1",
        "1 2",
        "2 ** 100000",
        "1.5",
        '"a"',
        "LOOP",
        "8'hxx",
    ],
)
def test_what_cannot_be_evaluated_is_unknown(text):
    constants = Constants()
    constants.define("LOOP", "LOOP + 1")
    with pytest.raises(Unknown):
        constants.integer(text)


def test_overrides_win():
    constants = Constants(overrides={"N": "3"})
    constants.define("N", "8")
    assert constants.integer("N") == 3
