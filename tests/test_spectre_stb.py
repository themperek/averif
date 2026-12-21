"""Unit tests for Spectre stb loop-gain mapping (no Spectre binary required)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from averif.lib import loop_phase_margin, phase_margin
from averif.measure import Invalid
from averif.measure import Wave
from averif.sim.base import SimRequest
from averif.sim.psf import find_analysis_files, read_psf, read_psfascii
from averif.sim.spectre import SpectreSimulator, _normalize_stb_loop_gain
from averif.testing import SyntheticContext


def _minimal_request(tmp_path: Path, save: tuple[str, ...], resolved: dict[str, str] | None = None) -> SimRequest:
    tb = tmp_path / "tb.cir"
    tb.write_text("Vdd vdd 0 1.2\n", encoding="utf-8")
    dut = tmp_path / "dut.cir"
    dut.write_text(".subckt x a\n.ends\n", encoding="utf-8")
    corner = tmp_path / "tt.scs"
    corner.write_text("simulator lang=spectre\n", encoding="utf-8")
    ac = tmp_path / "ac.cir"
    ac.write_text(".ac dec 10 1 1G\n", encoding="utf-8")
    return SimRequest(
        analysis="ac",
        testbench=tb,
        netlist=dut,
        corner_file=corner,
        params={"temperature": 27.0, "vcm": 0.6},
        save=save,
        resolved=resolved or {},
        corner="tt",
        analysis_template=ac,
    )


def test_render_rejects_empty_save(tmp_path: Path):
    with pytest.raises(RuntimeError, match="save=\\[\\.\\.\\.\\]"):
        SpectreSimulator().render(_minimal_request(tmp_path, ()))


def test_render_selective_save_default(tmp_path: Path):
    text = SpectreSimulator().render(_minimal_request(tmp_path, ("role:output",), {"role:output": "out"})).text
    assert "save=selected" in text
    assert "save out" in text
    assert "save=all" not in text


def test_render_save_star_emits_all(tmp_path: Path):
    text = SpectreSimulator().render(_minimal_request(tmp_path, ("*",))).text
    assert "save=all" in text
    assert "save=selected" not in text


def test_normalize_stb_phase_matches_phase_margin_convention():
    freq = np.logspace(0, 8, 50)
    ugf = 1e7
    # Spectre-like: DC near +180°, UGF near +90° → Spectre PM ≈ 90°.
    phase_spectre = 180.0 - 90.0 * (np.log10(freq) / np.log10(ugf))
    arrays = {
        "freq": freq,
        "loopGain": ugf / freq,
        "loopGain__phase_deg": phase_spectre,
    }
    norm = _normalize_stb_loop_gain(arrays)
    phase = norm["loopGain__phase_deg"]
    assert abs(phase[0]) < 1e-6
    wave = Wave(freq, ugf / freq, phase)
    ugf_found = wave.db20().crossing(0.0, edge="falling")
    assert ugf_found is not None
    pm = 180.0 + float(wave.phase_deg().value_at(f=ugf_found))
    assert abs(pm - 90.0) < 1.0


def test_find_analysis_files_prefers_loop_gain_over_margin(tmp_path: Path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "stb.margin.stb").write_text("HEADER\nEND\n", encoding="utf-8")
    (raw / "stb.stb").write_text('HEADER\nVALUE\n"freq" 1\nEND\n', encoding="utf-8")
    found = find_analysis_files(raw)
    assert found["stb"].name == "stb.stb"
    assert found["stb_margin"].name == "stb.margin.stb"


def test_dataset_maps_probe_to_loop_gain(tmp_path: Path):
    raw = tmp_path / "raw"
    raw.mkdir()
    # Minimal psfascii stb with complex loopGain near Spectre convention.
    (raw / "stb.stb").write_text(
        "\n".join(
            [
                "HEADER",
                '"analysis type" "stb"',
                "TYPE",
                "SWEEP",
                '"freq" "sweep"',
                "TRACE",
                '"loopGain" "LOOPGAIN"',
                "VALUE",
                '"freq" 1.0',
                '"loopGain" (-100.0 0.0)',
                '"freq" 1e7',
                '"loopGain" (-0.707 0.707)',
                '"freq" 1e8',
                '"loopGain" (-0.01 0.0)',
                "END",
                "",
            ]
        ),
        encoding="utf-8",
    )
    sim = SpectreSimulator()
    waves = sim.dataset(raw, ("role:feedback_probe",), {"role:feedback_probe": "iprobe0"})
    wave = waves["role:feedback_probe"]
    assert wave.phase is not None
    assert abs(float(wave.phase[0])) < 1e-6
    arrays = read_psf(raw / "stb.stb")
    assert "loopGain" in arrays
    # Ascii path still works via psf-parser / fallback.
    assert "loopGain" in read_psfascii(raw / "stb.stb")


def test_phase_margin_measure_on_synthetic_stb():
    freq = np.unique(np.concatenate([np.logspace(0, 9, 400), [50e6]]))
    freq.sort()
    magnitude = 50e6 / freq
    phase = (75.0 - 180.0) * (np.log10(freq) / np.log10(50e6))
    ctx = SyntheticContext(
        params={"temperature": 27.0, "cload": 1e-12},
        waves={"role:feedback_probe": (freq, magnitude, phase)},
    )
    value = phase_margin(ctx, "role:feedback_probe")
    assert abs(float(value) - 75.0) < 0.5
    found = loop_phase_margin(Wave(freq, magnitude, phase))
    assert found is not None
    assert abs(found.margin_deg - 75.0) < 0.5
    assert found.ugf > 0


def test_loop_phase_margin_is_none_without_phase_or_crossing():
    freq = np.logspace(0, 6, 32)
    assert loop_phase_margin(Wave(freq, np.full_like(freq, 10.0))) is None
    flat = Wave(freq, np.full_like(freq, 10.0), np.zeros_like(freq))
    assert loop_phase_margin(flat) is None
    ctx = SyntheticContext(
        params={"temperature": 27.0},
        waves={"role:feedback_probe": (freq, 50e6 / freq)},
    )
    value = phase_margin(ctx, "role:feedback_probe")
    assert isinstance(value, Invalid)
    assert "phase" in value.reason
