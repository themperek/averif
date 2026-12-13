"""License-free tests of the pixel measures with SyntheticContext."""

import numpy as np
import pytest
from conftest import measures as m

from averif.measure import Invalid
from averif.testing import SyntheticContext

PARAMS = {"vdd": 1.2, "vfbk_e": 0.40, "vfbk_h": 0.80}
T = np.linspace(0.0, 1.5e-6, 15001)


def _pulse_wave(amplitude: float, baseline: float = 0.4, t_peak: float = 45e-9, slope: float = 0.6e6):
    """Fast rise to the peak at t_peak, then a linear return (Krummenacher)."""
    rise = np.clip((T - m.T_INJ) / (t_peak - m.T_INJ), 0.0, 1.0) * amplitude
    fall = np.clip(abs(amplitude) - slope * np.clip(T - t_peak, 0.0, None), 0.0, None) * np.sign(amplitude)
    return baseline + np.where(T < t_peak, rise, fall)


def _digital(t_rise: float | None, t_fall: float | None = None, high_at_start: bool = False):
    y = np.full_like(T, 1.2 if high_at_start else 0.0)
    if t_rise is not None:
        y[T >= t_rise] = 1.2
    if t_fall is not None:
        y[T >= t_fall] = 0.0
    return (T, y)


def test_helpers():
    assert m.electrons(3650.0) == pytest.approx(1000.0)
    assert m.pulse_peak(3650.0, "e") == pytest.approx(1000 * m.Q_E / 1e-9)
    assert m.pulse_peak(3650.0, "h") == pytest.approx(-1000 * m.Q_E / 1e-9)
    ctx = SyntheticContext(params=PARAMS)
    assert m.trim_params(ctx, 16) == {"b0": 0.0, "b1": 0.0, "b2": 0.0, "b3": 0.0, "b4": 1.2}
    assert m.trim_params(ctx, 31)["b0"] == 1.2
    assert m.polarity_params(ctx, "h") == {"pol": 1.2, "vfbk": 0.80}
    assert m.calibration(SyntheticContext(corner="mc", mc=3)) == {"corner": "tt", "mc": None}
    assert m.calibration(SyntheticContext(corner="ss")) == {"corner": "ss", "mc": None}
    with pytest.raises(ValueError):
        m.sign("x")


def test_quiescent_current():
    ctx = SyntheticContext(params=PARAMS, waves={"role:supply": ([0.0], [-3.8e-6])})
    assert m.quiescent_current(ctx, polarity="e") == pytest.approx(3.8e-6)
    assert ctx.last_run.marks[0].kind == "hline"


@pytest.mark.parametrize("polarity,amplitude,baseline", [("e", 0.09, 0.4), ("h", -0.09, 0.8)])
def test_pulse_amplitude_and_peaking(polarity, amplitude, baseline):
    waves = {"role:csa_out": (T, _pulse_wave(amplitude, baseline)), "role:output": _digital(None)}
    ctx = SyntheticContext(params=PARAMS, waves=waves)
    assert m.pulse_amplitude(ctx, energy_keV=10.0, polarity=polarity) == pytest.approx(0.09, rel=1e-3)
    assert ctx.last_run.marks[-1].kind == "point"
    assert m.peaking_time(ctx, energy_keV=10.0, polarity=polarity) == pytest.approx(25e-9, abs=0.2e-9)
    assert ctx.last_run.marks[-1].kind == "span"


def test_charge_gain_and_nonlinearity():
    ctx = SyntheticContext(params=PARAMS, needs={m.pulse_amplitude: 0.0445})
    assert m.charge_gain(ctx, polarity="e") == pytest.approx(0.0445 / m.electrons(5000.0))

    def amplitude(energy_keV, polarity):
        return 9e-3 * energy_keV * (1 + 0.002 * energy_keV)

    ctx = SyntheticContext(params=PARAMS, needs={m.pulse_amplitude: amplitude})
    assert m.gain_nonlinearity(ctx, polarity="e") == pytest.approx(1.08 / 1.01 - 1)
    assert m.gain_nonlinearity(ctx, polarity="e", max_keV=10.0) == pytest.approx(1.02 / 1.01 - 1)


def test_enc():
    freq = np.linspace(1e3, 1e6, 1001)
    density = np.full_like(freq, 1e-6)  # 1 uV/sqrt(Hz) over ~1 MHz -> ~1 mV rms
    ctx = SyntheticContext(
        params=PARAMS,
        needs={m.charge_gain: 32e-6},
        waves={"onoise_spectrum": (freq, density)},
    )
    v_rms = 1e-6 * np.sqrt(1e6 - 1e3)
    assert m.enc(ctx, polarity="e") == pytest.approx(v_rms / 32e-6 * m.EH_PAIR_EV, rel=1e-6)


def _threshold_bench(baseline: float, gain_v_per_eV: float, polarity: str = "e"):
    """Synthetic pixel: fires when the pulse height exceeds |vthr - V_trip(code)|."""
    s = m.sign(polarity)

    def waves(analysis, params):
        if analysis == "dcop":
            return {"role:csa_out": ([0.0], [baseline])}
        energy_eV = abs(params["iqin"]) * m.T_PULSE / m.Q_E * m.EH_PAIR_EV
        code = sum(int(params[f"b{bit}"] > 0.6) << bit for bit in range(5))
        trip = baseline + s * (15.5 - code) * 1e-3
        fired = energy_eV * gain_v_per_eV > s * (params["vthr"] - trip)
        return {"role:output": _digital(30e-9 if fired else None)}

    return waves


@pytest.mark.parametrize("polarity", ["e", "h"])
def test_threshold_dac_bisects_the_global_threshold(polarity):
    # The CSA baseline sits 5 mV off vfbk; the search starts from the baseline.
    baseline = PARAMS[f"vfbk_{polarity}"] + 5e-3
    ctx = SyntheticContext(params=PARAMS, waves=_threshold_bench(baseline, 9e-6, polarity))
    vthr = m.threshold_dac(ctx, threshold_keV=3.0, polarity=polarity)
    # Mid code 16 shifts the trip point by -0.5 LSB (0.5 mV) towards the baseline.
    expected = baseline + m.sign(polarity) * (3000 * 9e-6 - 0.5e-3)
    assert vthr == pytest.approx(expected, abs=3e-5)


def test_threshold_energy_bisects_the_charge():
    ctx = SyntheticContext(params={**PARAMS, "vthr": 0.43}, waves=_threshold_bench(0.40, 9e-6))
    energy = m.threshold_energy(ctx, polarity="e", trim_code=16)
    assert energy == pytest.approx((0.03 + 0.5e-3) / 9e-6, abs=3.0)


def test_threshold_energy_of_a_pixel_firing_without_charge_is_zero():
    ctx = SyntheticContext(params={**PARAMS, "vthr": 0.43}, waves={"role:output": _digital(None, high_at_start=True)})
    assert m.threshold_energy(ctx, polarity="e") == 0.0


def test_threshold_energy_of_a_pixel_that_never_fires_is_invalid():
    ctx = SyntheticContext(params={**PARAMS, "vthr": 0.43}, waves={"role:output": _digital(None)})
    assert isinstance(m.threshold_energy(ctx, polarity="e"), Invalid)


def test_codes_by_sensitivity():
    assert m.codes_by_sensitivity("e") == list(range(32))
    assert m.codes_by_sensitivity("h") == list(range(31, -1, -1))


def _trimmed_pixel(polarity: str):
    """Synthetic pixel threshold versus trim code (slightly nonlinear for electrons)."""
    if polarity == "e":
        return lambda code: 3100.0 - 150.0 * (code - 16) - 3.0 * (code - 16) ** 2
    return lambda code: 3100.0 + 150.0 * (code - 16)


def _equalization_ctx(polarity: str):
    threshold = _trimmed_pixel(polarity)

    def waves(analysis, params):
        energy_eV = abs(params["iqin"]) * m.T_PULSE / m.Q_E * m.EH_PAIR_EV
        code = sum(int(params[f"b{bit}"] > 0.6) << bit for bit in range(5))
        return {"role:output": _digital(30e-9 if energy_eV >= threshold(code) - 1e-6 else None)}

    needs = {
        m.threshold_dac: 0.43,
        m.threshold_energy: lambda trim_code, **_: threshold(trim_code),
    }
    return SyntheticContext(params=PARAMS, needs=needs, waves=waves, corner="mc", mc=1)


@pytest.mark.parametrize(
    "polarity,target_keV,code,error",
    [
        ("e", 3.0, 17, -53.0),  # 16 -> 3100 eV, 17 -> 2947 eV
        ("h", 3.0, 15, -50.0),  # 16 -> 3100 eV, 15 -> 2950 eV
        ("e", 6.0, 0, 4732.0 - 6000.0),  # out of range: least sensitive code
        ("e", 0.1, 31, 175.0 - 100.0),  # out of range: most sensitive code
    ],
)
def test_equalized_code(polarity, target_keV, code, error):
    ctx = _equalization_ctx(polarity)
    assert m.equalized_code(ctx, target_keV, polarity) == code
    assert ctx.sim_calls[-1][1]["vthr"] == 0.43
    ctx = _equalization_ctx(polarity)
    assert m.trimmed_threshold_error(ctx, threshold_keV=target_keV, polarity=polarity) == pytest.approx(error)


def test_equalization_measures():
    ctx = _equalization_ctx("e")
    assert m.untrimmed_threshold_error(ctx, threshold_keV=3.0, polarity="e") == pytest.approx(100.0)
    # Code 0 -> 4732 eV, code 31 -> 175 eV.
    assert m.trim_coverage(ctx, threshold_keV=3.0, polarity="e") == pytest.approx(1732.0)
    assert m.trim_coverage(ctx, threshold_keV=6.0, polarity="e") < 0
    assert m.trim_lsb(ctx, threshold_keV=3.0, polarity="e") == pytest.approx((4732.0 - 175.0) / 31)


def _hit_ctx(out):
    waves = {"role:csa_out": (T, _pulse_wave(0.09)), "role:output": out}
    return SyntheticContext(params=PARAMS, needs={m.threshold_dac: 0.427}, waves=waves)


def test_hit_toa_and_tot():
    ctx = _hit_ctx(_digital(40e-9, 260e-9))
    assert m.hit(ctx, energy_keV=10.0, polarity="e") == 1.0
    assert ctx.sim_calls[-1][1]["vthr"] == 0.427
    assert m.time_of_arrival(ctx, energy_keV=10.0) == pytest.approx(20e-9, abs=0.2e-9)
    assert m.tot(ctx, energy_keV=10.0) == pytest.approx(220e-9, abs=0.2e-9)
    assert ctx.last_run.marks[-1].kind == "span"


def test_hit_edge_cases():
    assert m.hit(_hit_ctx(_digital(None)), energy_keV=2.0) == 0.0
    assert isinstance(m.hit(_hit_ctx(_digital(None, high_at_start=True)), energy_keV=2.0), Invalid)
    assert isinstance(m.tot(_hit_ctx(_digital(40e-9)), energy_keV=40.0), Invalid)
    assert isinstance(m.time_of_arrival(_hit_ctx(_digital(None))), Invalid)


def test_tot_min_step():
    ladder = dict(zip(m.TOT_KEV, [90e-9, 120e-9, 180e-9, 220e-9, 300e-9, 370e-9, 510e-9, 650e-9]))
    ctx = SyntheticContext(params=PARAMS, needs={m.tot: lambda energy_keV, **_: ladder[energy_keV]})
    assert m.tot_min_step(ctx, polarity="e") == pytest.approx(30e-9)
