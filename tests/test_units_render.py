"""Unit parsing and identifier-only substitution."""

import pytest

from averif.errors import PlanError
from averif.render import referenced_tokens, substitute
from averif.units import format_compact, format_display, parse_quantity, parse_value, units_compatible


def test_parse_spice_numbers():
    assert parse_value("20u") == pytest.approx(20e-6)
    assert parse_value("1.2") == pytest.approx(1.2)
    assert parse_value("100f") == pytest.approx(100e-15)
    assert parse_value("-20m") == pytest.approx(-0.02)


def test_parse_quantities():
    value, unit = parse_quantity("50 uA")
    assert value == pytest.approx(50e-6)
    assert unit == "A"
    value, unit = parse_quantity("100 ps")
    assert value == pytest.approx(100e-12)
    assert unit == "s"
    value, unit = parse_quantity("38 dB")
    assert value == pytest.approx(38)
    assert unit == "dB"
    value, unit = parse_quantity("0.5 fC")
    assert value == pytest.approx(0.5e-15)
    assert unit == "C"


def test_prefixed_denominator_parses_to_volts_per_second():
    value, unit = parse_quantity("10 V/us")
    assert value == pytest.approx(10e6)
    assert unit == "V/s"
    value, unit = parse_quantity("5 mV/ns")
    assert value == pytest.approx(5e6)
    assert unit == "V/s"
    assert units_compatible("V/s", "V/us")
    assert format_display(12.5e6, "V/s") == "12.50 V/us"


def test_format_display_and_compact():
    assert format_display(40.8e-6, "A") == "40.80 uA"
    assert format_display(0.00342, "V") == "3.42 mV"
    assert format_compact(5e-12) == "5p"
    assert format_compact(1.2) == "1.2"


def test_substitution_leaves_spice_expressions():
    text = "Vsrc inp inn {vcm + vos/2}\nC1 out 0 {cload}\n"
    rendered = substitute(text, {"cload": "5p"}, source="tb")
    assert "{vcm + vos/2}" in rendered
    assert "C1 out 0 5p" in rendered


def test_rnl_templates_are_not_parameters():
    text = '* @TEXT("${name}", key="name");\nC1 out 0 {cload}\n* @TEXT("${w}/${l}")\n'
    assert referenced_tokens(text) == ["cload"]
    rendered = substitute(text, {"cload": "5p"}, source="dut.cir")
    assert '${name}' in rendered
    assert "${w}/${l}" in rendered
    assert "C1 out 0 5p" in rendered


def test_substitution_rejects_unknown_identifiers():
    with pytest.raises(PlanError):
        substitute("R1 a b {not_a_param}", {}, source="tb")
