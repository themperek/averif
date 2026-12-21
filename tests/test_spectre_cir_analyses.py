"""Portable SPICE analysis templates translated for Spectre."""

from __future__ import annotations

from pathlib import Path

import pytest

from averif.sim.spectre import _DC_OP, _DC_OP_INFO, _cir_analysis_to_spectre, _maybe_wrap_montecarlo


def _translate(tmp_path: Path, text: str, analysis: str, **values: str) -> list[str]:
    template = tmp_path / f"{analysis}.cir"
    template.write_text(text, encoding="utf-8")
    return _cir_analysis_to_spectre(template, values, analysis)


def test_tran_with_options_and_maxstep(tmp_path: Path):
    lines = _translate(tmp_path, "* hit\n.option reltol=1e-4\n.tran 0.2n {tstop} 0 1n\n", "tran_hit", tstop="300n")
    assert lines == ["tran_hitOptions options reltol=1e-4", "tran_hit tran stop=300n maxstep=1n"]


def test_dc_sweep_of_a_source(tmp_path: Path):
    lines = _translate(tmp_path, ".dc Vthr {lo} {hi} 0.1m\n", "dc_thr", lo="0.3", hi="0.5")
    assert lines == ["dc_thr dc dev=Vthr param=dc start=0.3 stop=0.5 step=0.1m"]


def test_noise_referred_to_a_source(tmp_path: Path):
    assert _translate(tmp_path, ".noise v(csa_out) Iqin dec 20 1k 10G\n", "noise") == [
        "noise (csa_out 0) noise start=1k stop=10G dec=20 iprobe=Iqin"
    ]
    assert _translate(tmp_path, ".noise v(outp, outn) Vin dec 10 1 1G\n", "noise") == [
        "noise (outp outn) noise start=1 stop=1G dec=10 iprobe=Vin"
    ]


def test_op_and_ac(tmp_path: Path):
    assert _translate(tmp_path, ".op\n", "dcop") == [_DC_OP, _DC_OP_INFO]
    assert _translate(tmp_path, ".ac dec 10 1 1G\n", "ac") == [_DC_OP, "ac ac start=1 stop=1G dec=10"]
    assert "homotopy" not in _DC_OP
    assert "maxiters" not in _DC_OP


def test_malformed_ac_raises_instead_of_inventing_a_sweep(tmp_path: Path):
    with pytest.raises(RuntimeError, match="unsupported .ac"):
        _translate(tmp_path, ".ac lin 5 1 10\n", "ac")


def test_tran_without_stop_or_tstop_raises(tmp_path: Path):
    with pytest.raises(RuntimeError, match="stop"):
        _translate(tmp_path, ".tran 1p\n", "tran_hit")


def test_malformed_noise_raises(tmp_path: Path):
    with pytest.raises(RuntimeError, match="unsupported .noise"):
        _translate(tmp_path, ".noise v(out)\n", "noise")


def test_montecarlo_keeps_options_outside_the_block():
    wrapped = _maybe_wrap_montecarlo(["tran_hitOptions options reltol=1e-4", "tran_hit tran stop=300n"], 3)
    assert wrapped[0] == "tran_hitOptions options reltol=1e-4"
    assert wrapped[1].startswith("mcAverif montecarlo numruns=1 firstrun=3 ")
    assert wrapped[2:] == ["    tran_hit tran stop=300n", "}"]
