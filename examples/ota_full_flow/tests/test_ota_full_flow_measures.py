"""Fast license-free unit tests for examples/ota_full_flow custom measures."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from averif.measure import Invalid
from averif.testing import SyntheticContext

_MEASURES_PATH = Path(__file__).resolve().parents[1] / "measures.py"


def _load_measures():
    spec = importlib.util.spec_from_file_location("ota_full_flow_measures", _MEASURES_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_open_loop_dc_gain_and_noise_synthetic():
    mod = _load_measures()
    freq = np.logspace(0, 8, 81)
    vout = 100.0 / np.sqrt(1.0 + (freq / 1e5) ** 2)
    vinp = np.full_like(freq, 0.5)
    vinn = np.full_like(freq, -0.5)
    ctx_ac = SyntheticContext(
        waves={
            "role:output": (freq, vout),
            "role:input_p": (freq, vinp),
            "role:input_n": (freq, vinn),
        }
    )
    assert mod.open_loop_dc_gain(ctx_ac) == pytest.approx(40.0, abs=0.1)

    psd = np.full_like(freq, 1e-6)  # 1 uV/rtHz over 1e8 Hz -> ~10 mVrms
    ctx_n = SyntheticContext(waves={"onoise_spectrum": (freq, psd)})
    assert mod.open_loop_output_noise(ctx_n) == pytest.approx(10e-3, rel=0.05)


def test_output_swing_synthetic():
    mod = _load_measures()
    vin = np.linspace(0.8, 1.0, 51)
    vout = 0.2 + 1.4 / (1.0 + np.exp(-200.0 * (vin - 0.9)))
    ctx = SyntheticContext(waves={"role:output": (vin, vout)})
    swing = mod.output_swing(ctx)
    assert swing == pytest.approx(1.4, rel=0.02)
    assert ctx.last_run is not None
    assert len(ctx.last_run.marks) == 2


def test_input_offset_bisection_synthetic():
    mod = _load_measures()
    true_vos = 7.5e-3

    def waves_fn(_analysis: str, params: dict[str, float]):
        vos = params["vos"]
        vout = 1.5 if vos >= true_vos else 0.3
        return {"role:output": (np.array([0.0]), np.array([vout]))}

    ctx = SyntheticContext(params={"vcm": 0.9}, waves=waves_fn)
    found = mod.input_offset(ctx)
    assert abs(found - true_vos) < 0.3e-3
    assert ctx.last_run is not None
    assert len(ctx.last_run.marks) == 1


def test_step_delay_after_vos_synthetic():
    mod = _load_measures()
    t = np.linspace(0.0, 400e-9, 401)
    inp = np.where(t < 50e-9, 0.8, 1.0)
    out = 0.8 + 0.2 * (1.0 - np.exp(-np.maximum(0.0, t - 50e-9) / 15e-9))
    ctx = SyntheticContext(
        needs={mod.input_offset: 3.0e-3},
        waves={"role:input_p": (t, inp), "role:output": (t, out)},
    )
    td = mod.step_delay_after_vos(ctx)
    # 50% of exponential step: tau * ln(2) ~= 10.4 ns
    assert td == pytest.approx(15e-9 * np.log(2.0), rel=0.1)
    assert ctx.sim_calls[-1] == ("tran", {"vos": 3.0e-3})
    assert ctx.last_run is not None
    assert len(ctx.last_run.marks) == 1


def test_step_delay_flat_wave_is_invalid():
    mod = _load_measures()
    t = np.linspace(0.0, 400e-9, 101)
    flat = np.full_like(t, 0.9)
    ctx = SyntheticContext(
        needs={mod.input_offset: 0.0},
        waves={"role:input_p": (t, flat), "role:output": (t, flat)},
    )
    res = mod.step_delay_after_vos(ctx)
    assert isinstance(res, Invalid)
