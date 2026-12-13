"""Spectre Monte Carlo wrapping and PSF discovery under mcAverif raw/."""

from __future__ import annotations

from pathlib import Path

from averif.sim.psf import find_analysis_files
from averif.sim.spectre import _maybe_wrap_montecarlo


def test_montecarlo_wrap_pins_firstrun_and_seed():
    lines = _maybe_wrap_montecarlo(["tran_strobe tran stop=1.2n"], 3)
    assert lines[0].startswith("mcAverif montecarlo")
    assert "firstrun=3" in lines[0]
    assert "seed=42" in lines[0]
    assert "variations=mismatch" in lines[0]
    assert lines[1].strip().startswith("tran_strobe")
    assert lines[-1] == "}"


def test_montecarlo_wrap_honors_variations_process():
    lines = _maybe_wrap_montecarlo(["dcOp dc"], 1, variations="process")
    assert "variations=process" in lines[0]


def test_montecarlo_wrap_skipped_without_mc():
    assert _maybe_wrap_montecarlo(["dcOp dc"], None) == ["dcOp dc"]


def test_find_analysis_prefers_iteration_dc_over_montecarlo_sidecar(tmp_path: Path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "mcAverif_dcOp.montecarlo").write_bytes(b"not-a-wave")
    wave = raw / "mcAverif-001_dcOp.dc"
    wave.write_bytes(b"psf")
    found = find_analysis_files(raw)
    assert found["dc"] == wave
