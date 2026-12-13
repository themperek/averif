"""SI prefix parsing and display formatting."""

from __future__ import annotations

import re

_PREFIXES: dict[str, float] = {
    "f": 1e-15,
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "µ": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "G": 1e9,
    "T": 1e12,
}

_BASE_UNITS = {"V", "A", "s", "F", "C", "W", "H", "Hz", "Ohm", "ohm", "dB", "deg", "eV", "V/s"}

_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_QUANTITY = re.compile(rf"({_NUM})\s*([fpnuµmkKMGT])?([A-Za-z]+(?:/[A-Za-z]+)?)?\Z")


def _split_prefix(unit: str) -> tuple[str, float]:
    """`uA` -> (`A`, 1e-6). A unit that is already a base unit keeps factor 1."""
    if unit in _BASE_UNITS:
        return ("Ohm" if unit == "ohm" else unit), 1.0
    if len(unit) >= 2 and unit[0] in _PREFIXES and unit[1:] in _BASE_UNITS:
        rest = unit[1:]
        return ("Ohm" if rest == "ohm" else rest), _PREFIXES[unit[0]]
    return unit, 1.0


def _unit_scale(unit: str) -> tuple[str, float]:
    """Base unit and the factor to SI for `uA`, `V/us`, or `mV/ns`."""
    if "/" in unit:
        top, bottom = unit.split("/", 1)
        top_base, top_factor = _split_prefix(top)
        bottom_base, bottom_factor = _split_prefix(bottom)
        return f"{top_base}/{bottom_base}", top_factor / bottom_factor
    return _split_prefix(unit)


def canonical_unit(unit: str) -> str:
    """Return the base unit, stripping SI prefixes (`uA` -> `A`, `V/us` -> `V/s`)."""
    return _unit_scale(unit)[0]


def parse_quantity(text: str | float | int) -> tuple[float, str]:
    """Parse a number or quantity into `(si_value, base_unit)`.

    `base_unit` is empty for bare spice numbers such as `20u` or `1.2`.
    """
    if isinstance(text, bool):
        raise ValueError(f"cannot parse {text!r}")
    if isinstance(text, (int, float)):
        return float(text), ""
    raw = str(text).strip()
    try:
        return float(raw), ""
    except ValueError:
        pass
    match = _QUANTITY.fullmatch(raw)
    if match is None:
        raise ValueError(f"cannot parse quantity {text!r}")
    number = float(match.group(1))
    prefix = match.group(2) or ""
    unit = match.group(3) or ""
    if unit in ("dB", "deg") and prefix:
        raise ValueError(f"cannot apply an SI prefix to {unit} in {text!r}")
    scale = _PREFIXES[prefix] if prefix else 1.0
    base, unit_factor = _unit_scale(unit)
    return number * scale * unit_factor, base


def parse_value(text: str | float | int) -> float:
    """Parse a spice number (`"20u"`, `"1.2"`, `"100f"`) to a float."""
    value, unit = parse_quantity(text)
    if unit not in ("",):
        raise ValueError(f"expected a bare number, got unit {unit!r} in {text!r}")
    return value


def parse_number(value: str | float | int) -> float:
    """Coerce a numeric literal or SI-suffixed string (``"20u"``) to float."""
    if isinstance(value, bool):
        raise ValueError(f"cannot parse {value!r}")
    if isinstance(value, (int, float)):
        return float(value)
    return parse_value(value)


def units_compatible(measure_unit: str, limit_unit: str) -> bool:
    """True when a limit unit is dimensionally the same as a measure unit."""
    return canonical_unit(measure_unit) == canonical_unit(limit_unit)


def format_display(value: float, unit: str) -> str:
    """Format a base-unit value for a scorecard (`40.8e-6 A` -> `40.80 uA`)."""
    base = canonical_unit(unit)
    if base in ("dB", "deg", ""):
        suffix = f" {base}" if base else ""
        return f"{value:.2f}{suffix}"
    if base == "V/s":
        return f"{value * 1e-6:.2f} V/us"
    absolute = abs(value)
    ladder = (
        ("T", 1e12),
        ("G", 1e9),
        ("M", 1e6),
        ("k", 1e3),
        ("", 1.0),
        ("m", 1e-3),
        ("u", 1e-6),
        ("n", 1e-9),
        ("p", 1e-12),
        ("f", 1e-15),
    )
    prefix, scale = "f", 1e-15
    for name, factor in ladder:
        if absolute >= factor or name == "f":
            prefix, scale = name, factor
            break
    return f"{value / scale:.2f} {prefix}{base}"


def format_compact(value: float) -> str:
    """Format a spice number without a unit suffix (`5e-12` -> `5p`)."""
    if value == 0:
        return "0"
    absolute = abs(value)
    if absolute >= 1.0:
        if abs(value - round(value)) <= 1e-9 * max(1.0, absolute):
            return str(int(round(value)))
        return f"{value:.6g}"
    ladder = (
        ("m", 1e-3),
        ("u", 1e-6),
        ("n", 1e-9),
        ("p", 1e-12),
        ("f", 1e-15),
    )
    for name, factor in ladder:
        if absolute + 1e-30 >= factor:
            scaled = value / factor
            if abs(scaled - round(scaled)) <= 1e-6 * max(1.0, abs(scaled)):
                return f"{int(round(scaled))}{name}"
            return f"{scaled:.4g}{name}"
    return f"{value:.6g}"
