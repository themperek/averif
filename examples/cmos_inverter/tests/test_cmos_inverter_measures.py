"""Fast license-free unit tests for examples/cmos_inverter measures."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from averif.measure import Invalid
from averif.testing import SyntheticContext

_MEASURES_PATH = Path(__file__).resolve().parents[1] / "measures.py"


def _load_measures():
    spec = importlib.util.spec_from_file_location("cmos_inverter_measures", _MEASURES_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _waves():
    """Piecewise-linear IN/OUT: 20 ps input edges, 80 ps output edges (64 ps 10-90%)."""
    t = np.linspace(0.0, 1.6e-9, 1601)
    vdd = 1.8
    inp = np.interp(
        t,
        [0, 180e-12, 200e-12, 580e-12, 600e-12, 980e-12, 1000e-12, 1600e-12],
        [0, 0, vdd, vdd, 0, 0, vdd, vdd],
    )
    out = np.interp(
        t,
        [0, 200e-12, 280e-12, 600e-12, 680e-12, 1000e-12, 1080e-12, 1600e-12],
        [vdd, vdd, 0, 0, vdd, vdd, 0, 0],
    )
    return t, inp, out


def test_rise_fall_and_propagation_delay_synthetic():
    mod = _load_measures()
    t, inp, out = _waves()
    ctx = SyntheticContext(
        params={"vdd": 1.8},
        waves={"role:input": (t, inp), "role:output": (t, out)},
    )
    assert mod.rise_time(ctx) == pytest.approx(64e-12, rel=1e-6)
    assert ctx.last_run is not None
    kinds = [m.kind for m in ctx.last_run.marks]
    assert "span" in kinds

    assert mod.fall_time(ctx) == pytest.approx(64e-12, rel=1e-6)
    # 50% crossings: in rises 190 ps -> out falls 240 ps (tPHL 50 ps);
    # in falls 590 ps -> out rises 640 ps (tPLH 50 ps).
    assert mod.propagation_delay(ctx) == pytest.approx(50e-12, rel=1e-6)


def test_schematic_includes_load_cap(tmp_path):
    """The RNL schematic must draw the CL load capacitor, not just the MOS pair."""
    from averif.schematic import find_rnl, render_rnl_schematics

    if find_rnl() is None:
        pytest.skip("rnl CLI not available")
    dut = _MEASURES_PATH.parent / "dut" / "dut.cir"
    sheets = render_rnl_schematics(dut, tmp_path)
    assert sheets, "RNL produced no schematic sheet"
    svg = (tmp_path / Path(sheets[0]["path"]).name).read_text(encoding="utf-8")
    assert "#CL" in svg or ">CL<" in svg


def test_flat_output_is_invalid():
    mod = _load_measures()
    t = np.linspace(0.0, 1.6e-9, 161)
    flat = np.full_like(t, 0.9)
    ctx = SyntheticContext(
        params={"vdd": 1.8},
        waves={"role:input": (t, flat), "role:output": (t, flat)},
    )
    assert isinstance(mod.rise_time(ctx), Invalid)
    assert isinstance(mod.fall_time(ctx), Invalid)
    assert isinstance(mod.propagation_delay(ctx), Invalid)
