import pytest

from xdclint.tcl import Reader, Sub, Var, split_list


def read(text):
    commands, errors = Reader(text).script()
    return [[w.literal for w in c.words] for c in commands], [e.message for e in errors]


def test_words_and_separators():
    commands, errors = read('a b; c {d e} "f g"\n\n  h\\\n  i\n')
    assert commands == [["a", "b"], ["c", "d e", "f g"], ["h", "i"]]
    assert errors == []


def test_comments_only_start_a_command():
    assert read("# one\na b ;# two\nc # three\n")[0] == [["a", "b"], ["c", "#", "three"]]


def test_a_backslash_continues_a_comment():
    assert read("# one \\\nstill a comment\na\n")[0] == [["a"]]


def test_bus_indexes_are_not_commands():
    assert read("get_ports led[3]\nget_ports led[*]\nget_ports led[ 3 ]")[0] == [
        ["get_ports", "led[3]"],
        ["get_ports", "led[*]"],
        ["get_ports", "led[3]"],
    ]


def test_substitutions():
    [command], _ = Reader('set x "a$b[c d]${e f}"').script()
    literal, var, sub, braced = command.words[2].parts
    assert literal == "a"
    assert var == Var("b")
    assert isinstance(sub, Sub) and [w.literal for w in sub.commands[0].words] == ["c", "d"]
    assert braced == Var("e f")


def test_braces_nest_and_can_be_escaped():
    assert read(r"a {b {c d} \} e}")[0] == [["a", r"b {c d} \} e"]]


@pytest.mark.parametrize(
    "text, message",
    [
        ("a {b\nc d\n", "missing closing brace '}'"),
        ("a [b\nc d\n", "missing closing bracket ']'"),
        ('a "b\nc d\n', "missing closing quote '\"'"),
        ("a {b}c\nc d\n", "extra characters after closing brace"),
        ('a "b"c\nc d\n', "extra characters after closing quote"),
    ],
)
def test_reading_resumes_on_the_line_after_an_error(text, message):
    commands, errors = read(text)
    assert errors == [message]
    assert commands == [["c", "d"]]


@pytest.mark.parametrize(
    "text, items",
    [
        ("", []),
        (" a  b\n c ", ["a", "b", "c"]),
        ("{a b} c", ["a b", "c"]),
        ('"a b" c', ["a b", "c"]),
        (r"a\ b c", ["a b", "c"]),
        ("{a b", ["{a", "b"]),
        ('"a b', ['"a', "b"]),
    ],
)
def test_split_list(text, items):
    assert split_list(text) == items
