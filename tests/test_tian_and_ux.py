"""Tests for portable Tian loop-gain phase margin, default waveform PNGs, and beginner CLI UX."""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest

from averif import lib
from averif.cli import main
from averif.init import init_project
from averif.measure import Wave
from averif.testing import SyntheticContext


def _two_pole_tian_waves(
    *,
    a0: float = 100.0,
    fp1: float = 1e4,
    fp2: float = 1e6,
    zo: float = 10e3,
    zi: float = 50e3,
):
    """Exact small-signal voltages/currents for a loaded 2-pole inverting loop with Tian probe.

    Node ``a`` is the amplifier output: $V_a = -A(s) V_b + I_{out} Z_o$, where
    $I_{out} = I(V_{inj})$ enters ``a`` from ``b``.
    Node ``b`` is the inverting input with impedance $Z_i$ to ground:
    $V_b / Z_i = I_b + I_i$, with $I_b = -I(V_{inj})$ and $V_b - V_a = V_i$.
    True loop gain (including loading $Z_i / (Z_i + Z_o)$) is $T(s) = A(s) Z_i / (Z_i + Z_o)$.
    """
    freq = np.logspace(1, 8, 500)
    s = 1j * 2.0 * np.pi * freq
    a_s = a0 / ((1.0 + s / (2.0 * np.pi * fp1)) * (1.0 + s / (2.0 * np.pi * fp2)))

    def _solve(vi: float, ii: float):
        # V_b - (-A V_b - I_b Z_o) = V_i  =>  (1 + A) V_b + Z_o I_b = V_i
        # V_b / Z_i - I_b = I_i           =>  I_b = V_b / Z_i - I_i
        # Substitute I_b: ((1 + A) + Z_o / Z_i) V_b = V_i + Z_o I_i
        vb = (vi + zo * ii) / ((1.0 + a_s) + zo / zi)
        ib = vb / zi - ii
        i_vinj = -ib  # SPICE I(Vinj) flows from + (b) to - (a)
        v_wave = Wave(freq, np.abs(vb), phase=np.rad2deg(np.angle(vb)))
        i_wave = Wave(freq, np.abs(i_vinj), phase=np.rad2deg(np.angle(i_vinj)))
        return v_wave, i_wave

    t_exact = a_s * (zi / (zi + zo))
    return freq, t_exact, _solve


def test_tian_loop_gain_and_phase_margin_exact_with_bidirectional_loading():
    freq, t_exact, solve = _two_pole_tian_waves(a0=100.0, fp1=1e4, fp2=1e6, zo=10e3, zi=50e3)
    v1, i1 = solve(1.0, 0.0)
    v2, i2 = solve(0.0, 1.0)

    gain = lib.tian_loop_gain(v1, i1, v2, i2)
    assert np.allclose(gain.y, np.abs(t_exact), rtol=1e-6)
    expected_phase = np.rad2deg(np.unwrap(np.angle(t_exact)))
    assert np.allclose(gain.phase_deg().y, expected_phase, atol=1e-4)

    def _wave_fn(_analysis: str, params: dict) -> dict:
        if float(params.get("ac_v", 0.0)) > 0.5:
            return {"role:loop_v": v1, "role:loop_i": i1}
        return {"role:loop_v": v2, "role:loop_i": i2}

    ctx = SyntheticContext(waves=_wave_fn)
    pm = lib.tian_phase_margin(ctx, voltage="role:loop_v", current="role:loop_i")
    # Exact analytical check: |T(f)| = 1 where |A| = 1.2 => ~800 kHz, PM around 52 deg.
    exact_found = lib.loop_phase_margin(Wave(freq, np.abs(t_exact), phase=expected_phase))
    assert exact_found is not None
    assert pm == pytest.approx(exact_found.margin_deg, abs=1e-3)
    assert 40.0 < pm < 70.0


@pytest.mark.ngspice
def test_beginner_hello_ux_show_symlink_default_plot_and_sim_plot(tmp_path: Path, monkeypatch, capsys):
    if shutil.which("ngspice") is None:
        pytest.skip("ngspice is not on PATH")
    pytest.importorskip("matplotlib")

    dest = init_project(tmp_path / "hello", "rc")
    monkeypatch.chdir(dest)

    assert main(["run"]) == 0
    out = capsys.readouterr().out
    # Terminal summary shows Limit and Margin.
    assert "in [900 Hz, 1.1 kHz]" in out
    assert "%" in out

    # Convenience store/latest symlink works and points at the invocation with default Bode PNG.
    latest = dest / "store" / "latest"
    assert latest.is_symlink()
    assert (latest / "scorecard.md").is_file()
    bode = latest / "assets" / "B1_waveform.png"
    assert bode.is_file() and bode.stat().st_size > 0

    # `averif show` prints scorecard.md and `averif show --path` prints its path.
    assert main(["show"]) == 0
    shown = capsys.readouterr().out
    assert "# Scorecard: hello" in shown
    assert "assets/B1_waveform.png" in shown

    assert main(["show", "--path"]) == 0
    path_out = capsys.readouterr().out.strip()
    assert Path(path_out).is_file() and path_out.endswith("scorecard.md")

    # `averif keep` keeps the store/latest symlink valid after renaming the invocation dir.
    assert main(["keep", "--as", "v1"]) == 0
    capsys.readouterr()
    assert latest.is_symlink()
    assert (latest / "scorecard.md").is_file()
    assert "__v1" in str(latest.resolve())

    # `averif sim --analysis ac --plot` writes a PNG.
    custom_png = dest / "my_bode.png"
    assert main(["sim", "--analysis", "ac", "--plot", str(custom_png)]) == 0
    sim_out = capsys.readouterr().out
    assert "plot" in sim_out
    assert custom_png.is_file() and custom_png.stat().st_size > 0


@pytest.mark.ngspice
def test_ota_template_full_suite_and_default_plus_tian_figures(tmp_path: Path, monkeypatch, capsys):
    if shutil.which("ngspice") is None:
        pytest.skip("ngspice is not on PATH")
    pytest.importorskip("matplotlib")

    dest = init_project(tmp_path / "amp", "ota")
    monkeypatch.chdir(dest)

    assert main(["run"]) == 0
    out = capsys.readouterr().out
    for cid in ("S1", "S2", "PM1", "OP1", "P1"):
        assert cid in out

    assets = dest / "store" / "latest" / "assets"
    assert (assets / "S1_waveform.png").is_file()
    assert (assets / "S2_waveform.png").is_file()
    assert (assets / "PM1_tian_bode.png").is_file()
