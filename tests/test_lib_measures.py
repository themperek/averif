"""SyntheticContext tests for the built-in measures."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from averif.lib import (
    bandwidth_3db,
    cmrr,
    dc_gain,
    delay,
    gain_bandwidth,
    integrated_noise,
    offset_bisection,
    psrr,
    settling_time,
    slew_rate,
)
from averif.measure import Context, Invalid
from averif.testing import SyntheticContext


def _freqs() -> np.ndarray:
    return np.logspace(0, 6, 400)


def test_bandwidth_3db_on_a_single_pole():
    freq = _freqs()
    f3 = 1.0e3
    magnitude = 1.0 / np.sqrt(1.0 + (freq / f3) ** 2)
    ctx = SyntheticContext(waves={"out": (freq, magnitude)})
    value = bandwidth_3db(ctx, "out")
    assert abs(float(value) - f3) / f3 < 0.02
    assert ctx.last_run.marks[0].kind == "vline"


def test_bandwidth_3db_interpolates_in_log_frequency():
    freq = np.logspace(0, 6, 61)
    f3 = 1.0e3 / (2.0 * np.pi * 0.159)
    magnitude = 1.0 / np.sqrt(1.0 + (freq / f3) ** 2)
    ctx = SyntheticContext(waves={"out": (freq, magnitude)})
    value = bandwidth_3db(ctx, "out")
    assert abs(float(value) - f3) / f3 < 5e-5


def test_dc_gain_subtracts_a_differential_drive_as_phasors():
    freq = np.array([1.0, 10.0, 100.0])
    ctx = SyntheticContext(
        waves={
            "out": (freq, np.full(3, 100.0)),
            "inp": (freq, np.full(3, 0.5), np.zeros(3)),
            "inn": (freq, np.full(3, 0.5), np.full(3, 180.0)),
        }
    )
    value = dc_gain(ctx, "out", "inp", "inn")
    assert abs(float(value) - 40.0) < 1e-6
    assert ctx.last_run.marks[0].kind == "vline"


def test_dc_gain_with_a_grounded_negative_input():
    freq = np.array([1.0, 10.0])
    ctx = SyntheticContext(
        waves={"out": (freq, np.full(2, 10.0)), "inp": (freq, np.ones(2)), "inn": (freq, np.zeros(2))}
    )
    assert abs(float(dc_gain(ctx, "out", "inp", "inn")) - 20.0) < 1e-6


def test_dc_gain_is_invalid_without_drive():
    freq = np.array([1.0, 10.0])
    ctx = SyntheticContext(
        waves={"out": (freq, np.ones(2)), "inp": (freq, np.ones(2)), "inn": (freq, np.ones(2))}
    )
    assert isinstance(dc_gain(ctx, "out", "inp", "inn"), Invalid)


def test_bandwidth_3db_is_invalid_when_the_gain_never_falls():
    freq = _freqs()
    ctx = SyntheticContext(waves={"out": (freq, np.ones_like(freq))})
    value = bandwidth_3db(ctx, "out")
    assert isinstance(value, Invalid)


def test_gain_bandwidth_is_the_zero_db_crossing():
    freq = _freqs()
    a0 = 100.0
    f3 = 1.0e3
    magnitude = a0 / np.sqrt(1.0 + (freq / f3) ** 2)
    ctx = SyntheticContext(waves={"out": (freq, magnitude)})
    value = gain_bandwidth(ctx, "out")
    assert abs(float(value) - a0 * f3) / (a0 * f3) < 0.02
    assert ctx.last_run.marks[0].kind == "vline"


def test_gain_bandwidth_divides_by_the_input_amplitude():
    freq = _freqs()
    a0 = 100.0
    f3 = 1.0e3
    drive = 2.0
    magnitude = drive * a0 / np.sqrt(1.0 + (freq / f3) ** 2)
    ctx = SyntheticContext(waves={"out": (freq, magnitude), "inp": (freq, np.full(freq.shape, drive))})
    value = gain_bandwidth(ctx, "out", in_p="inp")
    assert abs(float(value) - a0 * f3) / (a0 * f3) < 0.02


def test_slew_rate_of_a_linear_ramp():
    time = np.linspace(0.0, 1.0e-6, 1001)
    wave = time / 1.0e-6
    ctx = SyntheticContext(waves={"out": (time, wave)})
    value = slew_rate(ctx, "out")
    assert abs(float(value) - 1.0e6) / 1.0e6 < 0.02
    assert ctx.last_run.marks[0].kind == "span"


def test_settling_time_stays_inside_the_band():
    time = np.array([0.0, 1e-6, 2e-6, 3e-6, 4e-6, 5e-6, 6e-6])
    wave = np.array([0.0, 0.5, 1.2, 0.98, 1.02, 1.0, 1.0])
    ctx = SyntheticContext(waves={"out": (time, wave)})
    value = settling_time(ctx, "out", tol=0.01)
    assert float(value) == 5e-6
    assert ctx.last_run.marks[0].kind == "vline"


def test_settling_time_is_measured_from_the_step():
    time = np.array([0.0, 1e-6, 2e-6, 3e-6, 4e-6, 5e-6, 6e-6, 7e-6])
    wave = np.array([0.0, 0.0, 0.5, 1.2, 0.98, 1.005, 1.0, 1.0])
    ctx = SyntheticContext(waves={"out": (time, wave)})
    value = settling_time(ctx, "out", tol=0.01, t_step="1u")
    assert abs(float(value) - 4e-6) < 1e-15
    assert ctx.last_run.marks[0].x0 == 5e-6


def test_settling_time_is_invalid_when_the_run_ends_early():
    time = np.linspace(0.0, 1e-6, 101)
    wave = 1.0 - np.exp(-time / 1e-6)
    ctx = SyntheticContext(waves={"out": (time, wave)})
    value = settling_time(ctx, "out", tol=0.01)
    assert isinstance(value, Invalid)
    assert "simulate longer" in value.reason


def test_psrr_is_the_ratio_of_signal_and_supply_gain():
    freq = np.array([1.0, 1.0e3, 1.0e6])

    def waves(analysis, _params):
        if analysis == "ac_psrr":
            return {"out": (freq, np.full(3, 0.1)), "vdd": (freq, np.ones(3))}
        return {"out": (freq, np.full(3, 100.0))}

    ctx = SyntheticContext(waves=waves)
    value = psrr(ctx, "out", "vdd")
    assert abs(float(value) - 60.0) < 0.1
    assert ctx.runs[-1].marks[0].kind == "vline"
    assert ctx.runs[-1].marks[0].x0 == 1.0


def test_cmrr_is_the_ratio_of_differential_and_common_mode_gain():
    freq = np.array([1.0, 1.0e3])

    def waves(analysis, _params):
        if analysis == "ac_cm":
            return {"out": (freq, np.full(2, 0.1))}
        return {"out": (freq, np.full(2, 100.0))}

    ctx = SyntheticContext(waves=waves)
    value = cmrr(ctx, "out", f="1k")
    assert abs(float(value) - 60.0) < 0.1
    assert ctx.runs[0].marks[0].kind == "vline"
    assert ctx.runs[0].marks[0].x0 == 1.0e3


def test_integrated_noise_of_a_flat_spectrum():
    freq = np.array([0.0, 1.0e6])
    density = np.array([1.0e-6, 1.0e-6])
    ctx = SyntheticContext(waves={"onoise_spectrum": (freq, density)})
    value = integrated_noise(ctx)
    assert abs(float(value) - 1.0e-3) / 1.0e-3 < 1e-6
    assert ctx.last_run.marks[0].kind == "span"


def test_delay_between_two_ramps():
    time = np.linspace(0.0, 5e-9, 501)
    start = np.clip(time / 1e-9, 0.0, 1.0)
    stop = np.clip((time - 2e-9) / 1e-9, 0.0, 1.0)
    ctx = SyntheticContext(waves={"clk": (time, start), "out": (time, stop)})
    value = delay(ctx, "clk", "out")
    assert abs(float(value) - 2e-9) < 2e-11
    assert ctx.last_run.marks[0].kind == "span"


def test_delay_auto_edge_follows_a_pulse_and_an_inverting_output():
    time = np.linspace(0.0, 10e-9, 1001)
    clk = np.clip(time / 1e-9, 0.0, 1.0) - np.clip((time - 5e-9) / 1e-9, 0.0, 1.0)
    out = 1.0 - np.clip((time - 2e-9) / 1e-9, 0.0, 1.0) + np.clip((time - 7e-9) / 1e-9, 0.0, 1.0)
    ctx = SyntheticContext(waves={"clk": (time, clk), "out": (time, out)})
    assert abs(float(delay(ctx, "clk", "out")) - 2e-9) < 2e-11
    explicit = delay(ctx, "clk", "out", edge_start="falling", edge_stop="rising")
    assert abs(float(explicit) - 2e-9) < 2e-11


def test_delay_rejects_an_unknown_edge():
    time = np.linspace(0.0, 1e-9, 11)
    ctx = SyntheticContext(waves={"clk": (time, time), "out": (time, time)})
    assert isinstance(delay(ctx, "clk", "out", edge_start="up"), Invalid)


def test_offset_bisection_finds_the_trip_point():
    def waves(_analysis, params):
        trial = float(params.get("vos", 0.0))
        ended = 1.2 if trial >= 0.01 else 0.0
        return {"out": (np.array([0.0, 1e-9]), np.array([0.0, ended]))}

    ctx = SyntheticContext(waves=waves)
    value = offset_bisection(ctx, "tran", "vos", "out", lo="-0.1", hi="0.1", tol="0.1m", level=0.6)
    assert abs(float(value) - 0.01) <= 1.0e-4
    assert ctx.last_run.marks[0].kind == "hline"


def test_measures_trace_on_a_stub_design():
    class _Design:
        parameters = {"vos": 0.0}
        analyses = {"ac": "tb", "tran": "tb", "ac_psrr": "tb", "ac_cm": "tb", "noise": "tb"}

        def resolve_role(self, token: str) -> str:
            return token

        def testbench_for(self, _analysis: str):
            return "tb", Path("tb.cir")

    ctx = Context(mode="trace", params={}, design=_Design())
    assert bandwidth_3db(ctx, "out") is not None
    assert gain_bandwidth(ctx, "out") is not None
    assert slew_rate(ctx, "out") is not None
    assert settling_time(ctx, "out") is not None
    assert psrr(ctx, "out", "vdd") is not None
    assert cmrr(ctx, "out") is not None
    assert integrated_noise(ctx) is not None
    assert delay(ctx, "clk", "out") is not None
    assert offset_bisection(ctx, "tran", "vos", "out", "-0.1", "0.1", "1m", 0.6) is not None
    assert {sim.analysis for sim in ctx.trace.sims} >= {"ac", "tran", "ac_psrr", "ac_cm", "noise"}


def test_trace_accepts_indexed_waveform_sample():
    """Planning must survive the usual ``wave.y[-1]`` read."""

    class _Design:
        parameters = {"vos": 0.0}
        analyses = {"dcop": "tb"}
        testbenches: dict[str, str] = {}

        def resolve_role(self, token: str) -> str:
            return token

        def testbench_for(self, _analysis: str, tb: str | None = None):
            return "tb", Path("tb.cir")

    ctx = Context(mode="trace", params={"vcm": 0.6}, design=_Design())

    def ends_above(_trial: float) -> bool:
        run = ctx.sim("dcop", params={"vos": 0.0}, save=["out"])
        return float(run.wave("out").y[-1]) >= ctx.param("vcm")

    assert ctx.bisect(ends_above, "-40m", "40m", "0.5m") is not None
    assert {sim.analysis for sim in ctx.trace.sims} == {"dcop"}
