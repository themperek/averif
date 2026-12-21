"""Spectre Monte Carlo wrapping and PSF discovery under mcAverif raw/."""

from __future__ import annotations

from pathlib import Path

from averif.sim.base import SimRequest
from averif.sim.psf import find_analysis_files
from averif.sim.spectre import SpectreSimulator, _maybe_wrap_montecarlo


def test_montecarlo_wrap_pins_firstrun_without_seed_by_default():
    lines = _maybe_wrap_montecarlo(["tran_strobe tran stop=1.2n"], 3)
    assert lines[0].startswith("mcAverif montecarlo")
    assert "firstrun=3" in lines[0]
    assert "seed=" not in lines[0]
    assert "variations=mismatch" in lines[0]
    assert lines[1].strip().startswith("tran_strobe")
    assert lines[-1] == "}"


def test_montecarlo_wrap_emits_user_seed():
    lines = _maybe_wrap_montecarlo(["tran_strobe tran stop=1.2n"], 3, seed=7)
    assert "seed=7" in lines[0]


def test_montecarlo_wrap_honors_variations_process():
    lines = _maybe_wrap_montecarlo(["dcOp dc"], 1, variations="process")
    assert "variations=process" in lines[0]


def test_montecarlo_wrap_skipped_without_mc():
    assert _maybe_wrap_montecarlo(["dcOp dc"], None) == ["dcOp dc"]


def _spectre_request(tmp_path: Path, **overrides: object) -> SimRequest:
    tb = tmp_path / "tb.scs"
    tb.write_text("Vdd vdd 0 dc 1.2\n", encoding="utf-8")
    dut = tmp_path / "dut.scs"
    dut.write_text("subckt x a\nends x\n", encoding="utf-8")
    fields: dict[str, object] = {
        "analysis": "dcop",
        "testbench": tb,
        "netlist": dut,
        "corner_file": None,
        "params": {"vdd": 1.2},
        "save": ("role:output",),
        "resolved": {"role:output": "out"},
        "corner": "tt",
    }
    fields.update(overrides)
    return SimRequest(**fields)  # type: ignore[arg-type]


def test_render_uses_simulator_defaults_when_nothing_supplied(tmp_path: Path):
    # No user options and no temperature -> simulatorOptions carries only the
    # rawfmt output plumbing; every simulation parameter is Spectre's default.
    rendered = SpectreSimulator().render(_spectre_request(tmp_path))
    assert "simulatorOptions options rawfmt=psfbin" in rendered.text
    assert "reltol" not in rendered.text
    assert "temp=" not in rendered.text
    assert "homotopy" not in rendered.text


def test_render_emits_only_user_options_and_temperature(tmp_path: Path):
    sim = SpectreSimulator(options={"reltol": "1e-5"})
    request = _spectre_request(tmp_path, params={"temperature": 125.0})
    rendered = sim.render(request)
    assert "simulatorOptions options temp=125 reltol=1e-5" in rendered.text
    assert "vabstol" not in rendered.text


def test_find_analysis_prefers_iteration_dc_over_montecarlo_sidecar(tmp_path: Path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "mcAverif_dcOp.montecarlo").write_bytes(b"not-a-wave")
    wave = raw / "mcAverif-001_dcOp.dc"
    wave.write_bytes(b"psf")
    found = find_analysis_files(raw)
    assert found["dc"] == wave
