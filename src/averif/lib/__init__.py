"""Built-in measures used by specs that do not define their own measures.py."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from averif.measure import Context, Invalid, TraceValue, TraceWave, Wave, invalid, measure
from averif.units import parse_number


@dataclass(frozen=True)
class LoopMargin:
    """Unity-gain frequency and phase margin of one loop-gain wave.

    Present only when both numbers exist. A missing crossing is ``None`` from
    :func:`loop_phase_margin`, not a margin with a blank frequency.
    """

    ugf: float
    margin_deg: float


def loop_phase_margin(gain: Wave) -> LoopMargin | None:
    """Phase margin at the falling 0 dB crossing of ``gain``.

    ``margin_deg`` is ``180 + phase`` at that crossing. Phase is the companion
    channel stored on the wave, never the angle of the real samples. Returns
    ``None`` when that channel is missing or the gain does not cross 0 dB.
    A trace-mode wave has no samples; the call still walks the crossing and
    returns a placeholder so planning can see the ``stb`` request.
    """
    if isinstance(gain, TraceWave):
        ugf = gain.db20().crossing(0.0, edge="falling")
        gain.phase_deg().value_at(f=ugf)
        return LoopMargin(ugf=float(ugf), margin_deg=180.0)
    if getattr(gain, "phase", None) is None:
        return None
    ugf = gain.db20().crossing(0.0, edge="falling")
    if ugf is None:
        return None
    phase = float(Wave(gain.x, np.asarray(gain.phase, dtype=float)).value_at(f=ugf))
    return LoopMargin(ugf=float(ugf), margin_deg=180.0 + phase)


def _phasor(wave: Wave, x: np.ndarray) -> np.ndarray:
    """Complex samples of an AC wave on ``x``: the magnitude with its stored phase."""
    phase = np.zeros_like(wave.y) if wave.phase is None else np.deg2rad(wave.phase)
    value = wave.y * np.exp(1j * phase)
    if len(wave.x) == len(x) and np.allclose(wave.x, x):
        return value
    return np.interp(x, wave.x, value.real) + 1j * np.interp(x, wave.x, value.imag)


def _transfer(run, out: str, in_p: str | None, in_n: str | None) -> Wave | Invalid:
    """$|V_{out}/(V_{in,p}-V_{in,n})|$ as a wave. The inputs subtract as phasors."""
    vout = run.wave(out)
    vin_p = run.wave(in_p) if in_p else None
    vin_n = run.wave(in_n) if in_n else None
    if isinstance(vout, TraceWave) or vin_p is None:
        if vin_n is not None and vin_p is None:
            return invalid("in_n needs in_p")
        return vout
    drive = _phasor(vin_p, vout.x)
    if vin_n is not None:
        drive = drive - _phasor(vin_n, vout.x)
    if np.any(np.abs(drive) == 0.0):
        return invalid("input drive is zero at some frequency")
    return Wave(vout.x, np.abs(_phasor(vout, vout.x) / drive))


def _inputs(*names: str | None) -> list[str]:
    return [name for name in names if name]


@measure(unit="dB")
def dc_gain(ctx: Context, out: str, in_p: str, in_n: str | None = None) -> float:
    """Open-loop DC gain $A_0 = 20\\log_{10}|V_{out}/(V_{in,p}-V_{in,n})|$ at 1 Hz."""
    run = ctx.sim("ac", save=[out, *_inputs(in_p, in_n)])
    ratio = _transfer(run, out, in_p, in_n)
    if isinstance(ratio, Invalid):
        return ratio
    gain = ratio.db20().value_at(f=1.0)
    run.mark_vline(1.0, label=f"A0 = {float(gain):.2f} dB", on=out)
    return gain


@measure(unit="deg")
def phase_margin(ctx: Context, probe: str) -> float:
    """Phase margin $\\mathrm{PM} = 180^\\circ + \\angle L(f_t)$ at the unity-gain crossing."""
    run = ctx.sim("stb", save=[probe])
    gain = run.wave(probe)
    found = loop_phase_margin(gain)
    if found is None:
        if getattr(gain, "phase", None) is None:
            return invalid("stb phase channel is missing")
        return invalid("loop gain does not cross 0 dB")
    run.mark_vline(found.ugf, label=f"PM = {found.margin_deg:.2f} deg", on=probe)
    return found.margin_deg


@measure(unit="A")
def quiescent_current(ctx: Context, supply: str) -> float:
    """Quiescent supply current $I_Q$ from the DC operating point."""
    run = ctx.sim("dcop", save=[supply])
    current = abs(float(run.wave(supply).value_at(t=0.0)))
    run.mark_hline(current, label=f"IQ = {current:.3g} A", on=supply)
    return current


def _hertz(value: float | str) -> float:
    return parse_number(value)


def _low_freq(wave: Wave, f_ref: float) -> float | TraceValue:
    return wave.value_at(f=f_ref)


def _rejection_db(signal: float | TraceValue, disturbance: float | TraceValue) -> float | TraceValue | None:
    """$20\\log_{10}|\\mathrm{signal}/\\mathrm{disturbance}|$, or None when a magnitude is zero."""
    if isinstance(signal, TraceValue) or isinstance(disturbance, TraceValue):
        return TraceValue("db")
    if signal <= 0.0 or disturbance <= 0.0:
        return None
    return 20.0 * math.log10(signal / disturbance)


_HALF_POWER_DB = 20.0 * math.log10(math.sqrt(2.0))


@measure(unit="Hz")
def bandwidth_3db(ctx: Context, out: str, analysis: str = "ac", f_ref: float = 10.0) -> float:
    """Half-power frequency $f_{-3\\,\\mathrm{dB}}$ where $|H(f)| = |H(f_{\\mathrm{ref}})|/\\sqrt{2}$.

    That is 3.01 dB down, so a single pole returns exactly $1/(2\\pi RC)$.
    """
    run = ctx.sim(analysis, save=[out])
    gain_db = run.wave(out).db20()
    f3 = gain_db.crossing(_low_freq(gain_db, f_ref) - _HALF_POWER_DB, edge="falling")
    if f3 is None:
        return invalid("gain never drops 3 dB inside the sweep")
    run.mark_vline(f3, label=f"f-3dB = {float(f3):.4g} Hz", on=out)
    return f3


@measure(unit="Hz")
def gain_bandwidth(
    ctx: Context,
    out: str,
    in_p: str | None = None,
    in_n: str | None = None,
    analysis: str = "ac",
) -> float:
    """Unity-gain frequency $f_t$ where $|V_{out}/(V_{in,p}-V_{in,n})| = 0\\,\\mathrm{dB}$.

    Without ``in_p`` the gain is $|V_{out}|$, which assumes an AC source of 1 V.
    A single pole also has $f_t = A_0 f_{-3\\,\\mathrm{dB}}$. This measure returns
    the 0 dB crossing, which stays correct when the response peaks.
    """
    run = ctx.sim(analysis, save=[out, *_inputs(in_p, in_n)])
    ratio = _transfer(run, out, in_p, in_n)
    if isinstance(ratio, Invalid):
        return ratio
    ft = ratio.db20().crossing(0.0, edge="falling")
    if ft is None:
        return invalid("gain does not cross 0 dB")
    run.mark_vline(ft, label=f"ft = {float(ft):.4g} Hz", on=out)
    return ft


def _slew_edges(wave: Wave) -> tuple[float, float, float] | None:
    """10% and 90% times of the first large edge, and the full peak-to-peak span."""
    span = float(wave.max() - wave.min())
    if span <= 0.0:
        return None
    vmin = float(wave.min())
    rising = abs(float(wave.y[0]) - vmin) <= abs(float(wave.y[0]) - float(wave.max()))
    lo = vmin + 0.1 * span
    hi = vmin + 0.9 * span
    if rising:
        t10 = wave.crossing(lo, edge="rising")
        t90 = wave.crossing(hi, edge="rising", after=t10)
    else:
        t10 = wave.crossing(hi, edge="falling")
        t90 = wave.crossing(lo, edge="falling", after=t10)
    if t10 is None or t90 is None or t90 <= t10:
        return None
    return t10, t90, span


@measure(unit="V/s")
def slew_rate(ctx: Context, out: str, analysis: str = "tran") -> float:
    """Slew rate $\\mathrm{SR} = 0.8\\,\\Delta V / (t_{90\\%}-t_{10\\%})$ on the first large edge."""
    run = ctx.sim(analysis, save=[out])
    wave = run.wave(out)
    if isinstance(wave, TraceWave):
        t10 = wave.crossing(0.0)
        t90 = wave.crossing(0.0)
        run.mark_span(t10, t90, label="slew", on=out)
        return t90
    found = _slew_edges(wave)
    if found is None:
        return invalid("waveform has no 10% to 90% edge")
    t10, t90, span = found
    rate = 0.8 * span / (t90 - t10)
    run.mark_span(t10, t90, label=f"SR = {rate:.4g} V/s", on=out)
    return rate


_SETTLED_TAIL = 0.05


@measure(unit="s")
def settling_time(
    ctx: Context,
    out: str,
    analysis: str = "tran",
    tol: float = 0.01,
    t_step: float | str = 0.0,
) -> float:
    """Settling time $t_s = t_{settle} - t_{step}$.

    $t_{settle}$ is the first time after which
    $|v(t)-v_\\infty| \\le \\mathrm{tol}\\,|v_\\infty-v(t_{step})|$ to the end of the run,
    with $v_\\infty$ the last sample. The output must stay inside the band for
    the last 5 % of the window after the step, otherwise the run is too short
    and the result is ``invalid``.
    """
    run = ctx.sim(analysis, save=[out])
    wave = run.wave(out)
    if isinstance(wave, TraceWave):
        run.mark_vline(wave.x_at_max(), label="settling", on=out)
        return wave.max()
    start = parse_number(t_step)
    keep = wave.x >= start
    x, y = wave.x[keep], wave.y[keep]
    if len(x) < 2:
        return invalid("no samples after the step")
    final = float(y[-1])
    step = final - float(wave.value_at(t=start))
    if abs(step) == 0.0:
        return invalid("waveform has no step")
    band = abs(float(tol) * step)
    inside = np.abs(y - final) <= band
    index = len(y) - 1
    while index > 0 and inside[index - 1]:
        index -= 1
    if index == 0 and bool(inside[0]):
        return invalid("waveform never leaves the settling band")
    settled = float(x[index])
    window = float(x[-1]) - start
    if float(x[-1]) - settled < _SETTLED_TAIL * window:
        return invalid("output is still outside the settling band near the end of the run; simulate longer")
    run.mark_vline(settled, label=f"ts = {settled - start:.4g} s", on=out)
    return settled - start


@measure(unit="dB")
def psrr(
    ctx: Context,
    out: str,
    supply: str,
    signal: str = "ac",
    supply_analysis: str = "ac_psrr",
    f: float = 1.0,
) -> float:
    """Power-supply rejection $\\mathrm{PSRR}(f) = 20\\log_{10}|A_v(f)/A_{dd}(f)|$."""
    f = _hertz(f)
    signal_run = ctx.sim(signal, save=[out])
    supply_run = ctx.sim(supply_analysis, save=[out, supply])
    gain = abs(signal_run.wave(out).value_at(f=f))
    vout = abs(supply_run.wave(out).value_at(f=f))
    vsupply = abs(supply_run.wave(supply).value_at(f=f))
    if isinstance(vsupply, TraceValue) or isinstance(vout, TraceValue):
        disturbance = TraceValue("add")
    elif vsupply == 0.0:
        return invalid("supply stimulus is zero")
    else:
        disturbance = vout / vsupply
    value = _rejection_db(gain, disturbance)
    if value is None:
        return invalid("PSRR ratio is zero")
    supply_run.mark_vline(f, label=f"PSRR = {float(value):.2f} dB", on=out)
    return value


@measure(unit="dB")
def cmrr(
    ctx: Context,
    out: str,
    diff_analysis: str = "ac",
    cm_analysis: str = "ac_cm",
    f: float = 1.0,
) -> float:
    """Common-mode rejection $\\mathrm{CMRR}(f) = 20\\log_{10}|A_{dm}(f)/A_{cm}(f)|$."""
    f = _hertz(f)
    diff_run = ctx.sim(diff_analysis, save=[out])
    cm_run = ctx.sim(cm_analysis, save=[out])
    adm = abs(diff_run.wave(out).value_at(f=f))
    acm = abs(cm_run.wave(out).value_at(f=f))
    value = _rejection_db(adm, acm)
    if value is None:
        return invalid("CMRR ratio is zero")
    diff_run.mark_vline(f, label=f"CMRR = {float(value):.2f} dB", on=out)
    return value


@measure(unit="V")
def integrated_noise(
    ctx: Context,
    spectrum: str = "onoise_spectrum",
    analysis: str = "noise",
) -> float:
    """Integrated noise $v_{n,\\mathrm{rms}} = \\sqrt{\\int S(f)^2\\,df}$ with $S$ in V/√Hz."""
    run = ctx.sim(analysis, save=[spectrum])
    wave = run.wave(spectrum)
    if isinstance(wave, TraceWave):
        rms = wave.integral()
    else:
        power = Wave(wave.x, np.square(wave.y)).integral()
        if power < 0.0:
            return invalid("noise spectrum integral is negative")
        rms = math.sqrt(power)
    run.mark_span(float(wave.x[0]), float(wave.x[-1]), label=f"vn = {float(rms):.4g} V", on=spectrum)
    return rms


_EDGES = ("auto", "rising", "falling")


def _edge_name(wave: Wave, edge: str, threshold: float, after: float | None = None) -> str:
    """``auto`` is the direction of the first crossing of ``threshold`` after ``after``."""
    if edge != "auto" or isinstance(wave, TraceWave):
        return "rising" if edge == "auto" else edge
    before = float(wave.y[0]) if after is None else float(wave.value_at(t=after))
    return "rising" if before < threshold else "falling"


def _fraction_level(wave: Wave, level: float) -> float:
    lo = float(wave.min())
    hi = float(wave.max())
    return lo + float(level) * (hi - lo)


@measure(unit="s")
def delay(
    ctx: Context,
    start: str,
    stop: str,
    analysis: str = "tran",
    level: float = 0.5,
    edge_start: str = "auto",
    edge_stop: str = "auto",
) -> float:
    """Delay $t_d = t_{stop}-t_{start}$ at ``level`` of each wave's own swing.

    ``edge_start`` and ``edge_stop`` are ``rising``, ``falling``, or ``auto``.
    ``auto`` takes the direction of the first crossing: from the start of the
    run for ``start``, and after $t_{start}$ for ``stop``.
    """
    for edge in (edge_start, edge_stop):
        if edge not in _EDGES:
            return invalid(f"edge must be auto, rising, or falling, got {edge!r}")
    run = ctx.sim(analysis, save=[start, stop])
    start_wave = run.wave(start)
    stop_wave = run.wave(stop)
    start_level = _fraction_level(start_wave, level)
    t_start = start_wave.crossing(start_level, edge=_edge_name(start_wave, edge_start, start_level))
    if t_start is None:
        return invalid("delay crossings were not found")
    stop_level = _fraction_level(stop_wave, level)
    t_stop = stop_wave.crossing(
        stop_level,
        edge=_edge_name(stop_wave, edge_stop, stop_level, after=t_start),
        after=t_start,
    )
    if t_start is None or t_stop is None:
        return invalid("delay crossings were not found")
    value = t_stop - t_start
    run.mark_span(t_start, t_stop, label=f"td = {float(value):.4g} s", on=stop)
    return value


@measure(unit="V")
def offset_bisection(
    ctx: Context,
    analysis: str,
    param: str,
    observe: str,
    lo: float | str,
    hi: float | str,
    tol: float | str,
    level: float | str,
) -> float:
    """Voltage parameter value at which ``observe`` ends at ``level``, found by bisection.

    ``param`` must be a voltage (an input offset or a threshold) because the
    result is declared in V. For a current or a code, write a measure with
    ``ctx.bisect`` and its own unit.
    """
    threshold = parse_number(level)

    def ends_above(trial: float) -> bool:
        run = ctx.sim(analysis, params={param: trial}, save=[observe])
        wave = run.wave(observe)
        if isinstance(wave, TraceWave):
            return True
        return float(wave.y[-1]) >= float(threshold)

    found = ctx.bisect(ends_above, lo=lo, hi=hi, tol=tol)
    if isinstance(found, (Invalid, TraceValue)):
        return found
    run = ctx.sim(analysis, params={param: found}, save=[observe])
    run.mark_hline(threshold, label=f"{param} = {float(found):.4g} V", on=observe)
    return float(found)


def tian_loop_gain(v_v: Wave, i_v: Wave, v_i: Wave, i_i: Wave) -> Wave:
    """Small-signal loop gain $T(s)$ via Tian's dual-injection method.

    Break the feedback loop into nodes ``a`` (upstream) and ``b`` (downstream)
    with a series voltage source ``Vinj b a DC 0 AC {ac_v}`` and a shunt
    current source ``Iinj 0 b DC 0 AC {ac_i}``. Measure $V(b)$ and $I(V_{inj})$
    in two AC runs: voltage injection ($ac_v=1, ac_i=0$) and current injection
    ($ac_v=0, ac_i=1$). With $i = -I(V_{inj})$ flowing from ``a`` to ``b``:

    $$N = 2(v_1 i_2 - i_1 v_2) + v_1 - i_2,\\qquad T = \\frac{N}{1 - N}.$$
    """
    if isinstance(v_v, TraceWave):
        return v_v
    x = v_v.x
    v1 = _phasor(v_v, x)
    i1 = -_phasor(i_v, x)
    v2 = _phasor(v_i, x)
    i2 = -_phasor(i_i, x)
    num = 2.0 * (v1 * i2 - i1 * v2) + v1 - i2
    denom = 1.0 - num
    safe = np.where(np.abs(denom) < 1e-30, 1e-30 + 0j, denom)
    loop = num / safe
    mag = np.abs(loop)
    phase = np.rad2deg(np.unwrap(np.angle(loop)))
    # Keep DC phase in (-180, 180] so negative feedback starts near 0 deg.
    if phase.size > 0:
        shift = round(float(phase[0]) / 360.0) * 360.0
        phase = phase - shift
    return Wave(x, mag, phase=phase)


@measure(unit="deg")
def tian_phase_margin(
    ctx: Context,
    voltage: str,
    current: str,
    analysis: str = "ac_stb",
    v_param: str = "ac_v",
    i_param: str = "ac_i",
) -> float:
    """Portable loop phase margin $\\mathrm{PM} = 180^\\circ + \\angle T(f_t)$ via Tian's method.

    Runs on both ``ngspice`` and ``spectre`` using a portable ``.cir`` testbench
    with ``Vinj b a DC 0 AC {ac_v}`` and ``Iinj 0 b DC 0 AC {ac_i}``, saving
    ``voltage`` ($V(b)$) and ``current`` ($I(V_{inj})$, e.g. ``Vinj:p``).
    """
    run_v = ctx.sim(analysis, params={v_param: 1.0, i_param: 0.0}, save=[voltage, current])
    run_i = ctx.sim(analysis, params={v_param: 0.0, i_param: 1.0}, save=[voltage, current])
    gain = tian_loop_gain(
        run_v.wave(voltage),
        run_v.wave(current),
        run_i.wave(voltage),
        run_i.wave(current),
    )
    found = loop_phase_margin(gain)
    if found is None:
        if getattr(gain, "phase", None) is None:
            return invalid("Tian loop-gain phase channel is missing")
        return invalid("loop gain does not cross 0 dB")
    run_v.mark_vline(found.ugf, label=f"PM = {found.margin_deg:.2f} deg", on=voltage)
    return found.margin_deg


@tian_phase_margin.figure(caption="Loop gain Bode plot (Tian)", slug="tian_bode")
def _tian_bode_figure(df, limit, fig_ctx):
    import matplotlib.pyplot as plt

    row = df.loc[df["value"].idxmin()]
    if len(fig_ctx.sims_for(row)) < 2:
        return None
    w_v = fig_ctx.waves_for(row, 0)
    w_i = fig_ctx.waves_for(row, 1)
    keys = list(w_v.keys())
    if len(keys) < 2:
        return None
    v_key, i_key = keys[0], keys[1]
    gain = tian_loop_gain(w_v[v_key], w_v[i_key], w_i[v_key], w_i[i_key])
    found = loop_phase_margin(gain)
    freq = gain.x
    mag_db = gain.db20().y
    phase = gain.phase_deg().y

    fig, (ax_mag, ax_ph) = plt.subplots(2, 1, sharex=True, figsize=(6.5, 4.6))
    ax_mag.semilogx(freq, mag_db, linewidth=1.6, label="|T(f)|")
    ax_mag.axhline(0.0, color="0.5", linestyle=":", linewidth=0.9)
    ax_mag.set_ylabel("Magnitude (dB)")
    ax_mag.grid(True, which="both", alpha=0.25)

    ax_ph.semilogx(freq, phase, linewidth=1.6, color="tab:orange", label="Phase")
    ax_ph.axhline(-180.0, color="0.5", linestyle=":", linewidth=0.9)
    if limit is not None and getattr(limit, "value", None) is not None:
        ax_ph.axhline(float(limit.value) - 180.0, color="tab:red", linestyle="--", linewidth=1.0, label=f"Limit ({limit.display()})")
    if found is not None:
        ax_mag.axvline(found.ugf, color="tab:green", linestyle="--", linewidth=1.1, label=f"ft = {found.ugf:.3g} Hz")
        ax_ph.axvline(found.ugf, color="tab:green", linestyle="--", linewidth=1.1)
        ax_ph.plot([found.ugf], [found.margin_deg - 180.0], "o", color="tab:green", label=f"PM = {found.margin_deg:.1f} deg")
    ax_ph.set_xlabel("Frequency (Hz)")
    ax_ph.set_ylabel("Phase (deg)")
    ax_ph.grid(True, which="both", alpha=0.25)
    ax_mag.legend(loc="best", fontsize=8)
    ax_ph.legend(loc="best", fontsize=8)
    corner = row.get("cond.corner", "")
    title = f"Loop Gain (Tian) — corner={corner}" if corner else "Loop Gain (Tian)"
    ax_mag.set_title(title)
    fig.tight_layout()
    return fig


@measure(unit="V")
def min_saturation_margin(
    ctx: Context,
    devices: list[str] | tuple[str, ...] | None = None,
    analysis: str = "dcop",
) -> float:
    """Minimum MOSFET saturation headroom $\\min_i (V_{ds,i} - V_{dsat,i})$ across operating point."""
    run = ctx.sim(analysis, save=["*"])
    op = run.oppoint()
    selected = [op.device(name) for name in devices] if devices else op.mos()
    if not selected:
        return invalid("no MOS devices in operating point")
    for dev in selected:
        if dev.region == "CUTOFF":
            return invalid(f"{dev.name} is in cutoff")
    worst = min(selected, key=lambda dev: dev.vds_margin)
    margin = worst.vds_margin
    if not isinstance(margin, TraceValue):
        run.mark_hline(margin, label=f"min(Vds-Vdsat) = {float(margin) * 1e3:.1f} mV ({worst.name})")
    else:
        run.mark_hline(margin, label="min(Vds-Vdsat)")
    return margin
