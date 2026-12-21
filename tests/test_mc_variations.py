"""MonteCarlo.variations: Spectre wiring and ngspice mismatch-only support."""

from __future__ import annotations

from pathlib import Path

import pytest

from averif.errors import PlanError
from averif.sim.base import SimRequest
from averif.sim.ngspice import NgspiceSimulator
from averif.sim.spectre import _maybe_wrap_montecarlo
from averif.spec import MonteCarlo


def test_montecarlo_default_variations_is_mismatch():
    assert MonteCarlo(samples=10).variations == "mismatch"


def test_montecarlo_rejects_unknown_variations():
    with pytest.raises(PlanError, match="variations"):
        MonteCarlo(samples=10, variations="foo")


def test_montecarlo_seed_defaults_to_none_and_validates():
    # Visible API default: sample i is pinned via seed=<seed+i> unless the
    # user explicitly opts out with seed=None (simulator RNG default).
    assert MonteCarlo(samples=10).seed == 42
    assert MonteCarlo(samples=10, seed=7).seed == 7
    assert MonteCarlo(samples=10, seed=None).seed is None
    with pytest.raises(PlanError, match="seed"):
        MonteCarlo(samples=10, seed=-1)


@pytest.mark.parametrize("variations", ["mismatch", "process", "all"])
def test_spectre_wrap_emits_requested_variations(variations: str):
    lines = _maybe_wrap_montecarlo(["tran_strobe tran stop=1.2n"], 3, variations=variations)
    assert f"variations={variations}" in lines[0]
    assert "firstrun=3" in lines[0]


def test_ngspice_allows_mismatch(tmp_path: Path):
    tb = tmp_path / "tb.cir"
    tb.write_text("* tb\n", encoding="utf-8")
    net = tmp_path / "dut.cir"
    net.write_text("* dut\n", encoding="utf-8")
    corner = tmp_path / "mc.cir"
    corner.write_text("* corner\n", encoding="utf-8")
    analysis = tmp_path / "tran_strobe.cir"
    analysis.write_text(".tran 1p 1.5n\n", encoding="utf-8")
    request = SimRequest(
        analysis="tran_strobe",
        testbench=tb,
        netlist=net,
        corner_file=corner,
        params={"temperature": 27.0},
        save=("outp",),
        resolved={"output_p": "outp"},
        corner="mc",
        mc=1,
        mc_variations="mismatch",
        analysis_template=analysis,
        mc_seed=42,
    )
    rendered = NgspiceSimulator().render(request)
    assert ".option seed=43" in rendered.text


@pytest.mark.parametrize("variations", ["process", "all"])
def test_ngspice_rejects_unimplemented_variations(variations: str, tmp_path: Path):
    tb = tmp_path / "tb.cir"
    tb.write_text("* tb\n", encoding="utf-8")
    net = tmp_path / "dut.cir"
    net.write_text("* dut\n", encoding="utf-8")
    corner = tmp_path / "mc.cir"
    corner.write_text("* corner\n", encoding="utf-8")
    request = SimRequest(
        analysis="tran_strobe",
        testbench=tb,
        netlist=net,
        corner_file=corner,
        params={"temperature": 27.0},
        save=("outp",),
        resolved={"output_p": "outp"},
        corner="mc",
        mc=1,
        mc_variations=variations,
    )
    with pytest.raises(RuntimeError, match="not implemented"):
        NgspiceSimulator().render(request)
