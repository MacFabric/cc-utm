import pytest

from utm.keys import check_ascii, combos_to_codes, parse_combo


def test_single_named_key():
    assert parse_combo("return") == [0x1C, 0x9C]


def test_modifier_order_make_then_reverse_break():
    # shift+tab: shift down, tab down, tab up, shift up
    assert parse_combo("shift+tab") == [0x2A, 0x0F, 0x8F, 0xAA]


def test_cmd_is_extended_left_gui_combined_encoding():
    # probe #5: extended keys are one combined integer; break = 0xE0xx | 0x80
    assert parse_combo("cmd+space") == [0xE05B, 0x39, 0xB9, 0xE0DB]


def test_extended_arrow_key():
    assert parse_combo("up") == [0xE048, 0xE0C8]


def test_letters_digits_and_fkeys():
    assert parse_combo("a") == [0x1E, 0x9E]
    assert parse_combo("3") == [0x04, 0x84]
    assert parse_combo("f12") == [0x58, 0xD8]


def test_aliases():
    assert parse_combo("command+a") == parse_combo("cmd+a")
    assert parse_combo("option+a") == parse_combo("alt+a")
    assert parse_combo("opt+a") == parse_combo("alt+a")
    assert parse_combo("ctrl+a") == parse_combo("control+a")
    assert parse_combo("enter") == parse_combo("return")
    assert parse_combo("esc") == parse_combo("escape")


def test_case_and_whitespace_insensitive():
    assert parse_combo(" Cmd + Shift + 3 ") == parse_combo("cmd+shift+3")


def test_sequence():
    assert combos_to_codes(["tab", "return"]) == parse_combo("tab") + parse_combo("return")
    assert combos_to_codes("tab") == parse_combo("tab")


@pytest.mark.parametrize("bad", ["", "cmd+", "hyper+a", "a+b", "cmd+cmd+a", "shift"])
def test_rejects(bad):
    with pytest.raises(ValueError):
        parse_combo(bad)


def test_unknown_key_named_in_error():
    with pytest.raises(ValueError, match="hyper"):
        parse_combo("hyper+a")


def test_check_ascii_accepts_printable_newline_tab():
    check_ascii('abc "q" \\ x\n\t~')


def test_check_ascii_rejects_and_names_character():
    with pytest.raises(ValueError, match="é"):
        check_ascii("café")
