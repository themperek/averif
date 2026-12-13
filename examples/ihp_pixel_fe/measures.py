"""Measures for the Timepix3-style pixel front-end (IHP SG13G2).

Energies are in eV (check arguments take keV). Polarity ``"e"`` collects
electrons (CSA output rises, threshold above the baseline); ``"h"`` collects
holes (CSA output falls, threshold below the baseline). Polarity is the
``pol`` configuration bit plus the per-polarity baseline DAC ``vfbk_e/h``.

Threshold equalization follows the Timepix procedure: one global threshold
DAC per chip (calibrated on the nominal pixel at mid trim), then a per-pixel
5-bit trim code found with test pulses at the target energy.
"""

from __future__ import annotations

import json
import math
from typing import Any

import pandas as pd

from averif import Context, FigureContext, Invalid, invalid, measure
from averif.units import format_compact

Q_E = 1.602176634e-19
EH_PAIR_EV = 3.65  # mean energy per electron-hole pair in silicon
T_INJ = 20e-9  # charge pulse start in tb/pixel.cir
T_PULSE = 1e-9  # 2 ns triangle: Q = I_peak * 1 ns
TRIM_MID = 16
TRIM_MAX = 31
THR_WINDOW = 0.4  # V: threshold DAC search range from the baseline
TSTOP_THR = 300e-9  # threshold bisections only need the pulse peak
TSTOP_TOT = 1.5e-6  # long enough for the 40 keV return to baseline
LINEARITY_KEV = (5.0, 10.0, 20.0, 30.0, 40.0)
TOT_KEV = (4.0, 5.0, 7.5, 10.0, 15.0, 20.0, 30.0, 40.0)


def electrons(energy_eV: float) -> float:
    """Number of electron-hole pairs a silicon sensor collects for `energy_eV`."""
    return energy_eV / EH_PAIR_EV


def sign(polarity: str) -> float:
    if polarity == "e":
        return 1.0
    if polarity == "h":
        return -1.0
    raise ValueError(f"polarity must be 'e' or 'h', got {polarity!r}")


def pulse_peak(energy_eV: float, polarity: str) -> float:
    """Peak of the triangular sensor current (`iqin`) that carries `energy_eV`."""
    return sign(polarity) * electrons(energy_eV) * Q_E / T_PULSE


def polarity_params(ctx: Context, polarity: str) -> dict[str, float]:
    sign(polarity)
    return {
        "pol": 0.0 if polarity == "e" else ctx.param("vdd"),
        "vfbk": ctx.param(f"vfbk_{polarity}"),
    }


def trim_params(ctx: Context, code: int) -> dict[str, float]:
    code = int(code)
    if not 0 <= code <= TRIM_MAX:
        raise ValueError(f"trim code {code} outside 0..{TRIM_MAX}")
    return {f"b{bit}": ctx.param("vdd") if (code >> bit) & 1 else 0.0 for bit in range(5)}


def calibration(ctx: Context) -> dict[str, Any]:
    """`ctx.need` overrides for chip-level settings (threshold DAC).

    The global threshold is set once per chip, so Monte Carlo pixels share the
    value found on the nominal pixel of the same corner (tt for `mc`).
    """
    corner = getattr(ctx, "corner", "tt")
    return {"corner": "tt" if corner == "mc" else corner, "mc": None}


def quiet_threshold(ctx: Context, polarity: str) -> float:
    """A threshold the CSA output never reaches (discriminator stays idle)."""
    return ctx.param(f"vfbk_{polarity}") + sign(polarity) * THR_WINDOW


def _pulse(
    ctx: Context,
    polarity: str,
    energy_keV: Any,
    vthr: Any,
    trim_code: int = TRIM_MID,
    tstop: float = TSTOP_THR,
    save: tuple[str, ...] = ("role:output",),
):
    params = {
        **polarity_params(ctx, polarity),
        **trim_params(ctx, trim_code),
        "vthr": vthr,
        "iqin": pulse_peak(energy_keV * 1e3, polarity),
        "tstop": tstop,
    }
    return ctx.sim("tran_hit", params=params, save=list(save))


def _fired(run, vdd: float) -> bool:
    """Output high at any time after the charge arrives (or already before)."""
    return run.wave("role:output").max(after=T_INJ) > vdd / 2


# ---------------------------------------------------------------- power


@measure(unit="A")
def quiescent_current(ctx: Context, polarity: str = "e") -> float:
    r"""Pixel analog supply current without charge, $I_q = -I(V_{dda})$."""
    run = ctx.sim(
        "dcop",
        params={**polarity_params(ctx, polarity), "vthr": quiet_threshold(ctx, polarity)},
        save=["role:supply"],
    )
    current = -run.wave("role:supply").value_at(t=0)
    run.mark_hline(current, f"I_q = {float(current) * 1e6:.2f} uA", on="role:supply")
    return current


# ---------------------------------------------------------------- CSA pulse


def _csa_pulse(ctx: Context, energy_keV: float, polarity: str):
    run = _pulse(
        ctx,
        polarity,
        energy_keV,
        quiet_threshold(ctx, polarity),
        tstop=TSTOP_THR,
        save=("role:csa_out", "role:output"),
    )
    csa = run.wave("role:csa_out")
    baseline = csa.value_at(t=T_INJ)
    if polarity == "e":
        peak, t_peak = csa.max(after=T_INJ), csa.x_at_max(after=T_INJ)
    else:
        peak, t_peak = csa.min(after=T_INJ), csa.x_at_min(after=T_INJ)
    return run, baseline, peak, t_peak


@measure(unit="V")
def pulse_amplitude(ctx: Context, energy_keV: float = 10.0, polarity: str = "e") -> float:
    r"""CSA pulse amplitude $A = s\,\left(v_{csa}(t_{pk}) - v_{csa}(t_{inj})\right)$,
    $s = +1$ for electrons and $-1$ for holes."""
    run, baseline, peak, t_peak = _csa_pulse(ctx, energy_keV, polarity)
    amplitude = sign(polarity) * (peak - baseline)
    run.mark_hline(baseline, "baseline", on="role:csa_out", style="reference")
    run.mark_point(t_peak, peak, f"A = {float(amplitude) * 1e3:.1f} mV", on="role:csa_out")
    return amplitude


@measure(unit="s")
def peaking_time(ctx: Context, energy_keV: float = 10.0, polarity: str = "e") -> float:
    r"""CSA peaking time $t_{pk} - t_{inj}$ from the start of the 2 ns charge pulse."""
    run, _baseline, peak, t_peak = _csa_pulse(ctx, energy_keV, polarity)
    run.mark_span(T_INJ, t_peak, f"t_peak = {float(t_peak - T_INJ) * 1e9:.1f} ns", on="role:csa_out")
    return t_peak - T_INJ


@measure(unit="V/e")
def charge_gain(ctx: Context, polarity: str = "e", energy_keV: float = 5.0) -> float:
    r"""Charge gain $G_q = A(E)\,/\,(E / w)$ with $w = 3.65$ eV per pair in silicon."""
    amplitude = ctx.need(pulse_amplitude, energy_keV=energy_keV, polarity=polarity)
    return amplitude / electrons(energy_keV * 1e3)


@measure(unit="")
def gain_nonlinearity(ctx: Context, polarity: str = "e", max_keV: float = 40.0) -> float:
    r"""Worst relative gain deviation $\max_E \left|\frac{A(E)/E}{A(5\,\mathrm{keV})/5\,\mathrm{keV}} - 1\right|$
    for $E$ in 5, 10, 20, 30, 40 keV up to `max_keV`."""
    reference = ctx.need(pulse_amplitude, energy_keV=LINEARITY_KEV[0], polarity=polarity) / LINEARITY_KEV[0]
    worst = 0.0
    for energy in LINEARITY_KEV:
        if energy > max_keV:
            break
        amplitude = ctx.need(pulse_amplitude, energy_keV=energy, polarity=polarity)
        worst = max(worst, abs(amplitude / energy / reference - 1.0))
    return worst


# ---------------------------------------------------------------- noise


@measure(unit="eV")
def enc(ctx: Context, polarity: str = "e") -> float:
    r"""Equivalent noise charge in energy units,
    $ENC = \frac{w}{G_q}\sqrt{\int_{1\,\mathrm{kHz}}^{10\,\mathrm{GHz}} S_{v,csa}(f)\,df}$
    (CSA output noise; the discriminator's own noise is not included)."""
    gain = ctx.need(charge_gain, polarity=polarity)
    run = ctx.sim(
        "noise",
        params={**polarity_params(ctx, polarity), "vthr": quiet_threshold(ctx, polarity)},
        save=["onoise_spectrum"],
    )
    density = run.wave("onoise_spectrum")
    v_rms = math.sqrt(float((density * density).integral()))
    run.mark_hline(v_rms, f"v_rms = {v_rms * 1e6:.0f} uV", on="onoise_spectrum", style="reference")
    return v_rms / gain * EH_PAIR_EV


# ---------------------------------------------------------------- threshold


def csa_baseline(ctx: Context, polarity: str) -> Any:
    """CSA output level without charge (operating point)."""
    run = ctx.sim(
        "dcop",
        params={**polarity_params(ctx, polarity), "vthr": quiet_threshold(ctx, polarity)},
        save=["role:csa_out"],
    )
    return run.wave("role:csa_out").value_at(t=0)


@measure(unit="V")
def threshold_dac(ctx: Context, threshold_keV: float = 3.0, polarity: str = "e") -> float:
    r"""Global threshold $V_{thr}$ at which the pixel (mid trim code) just fires
    for a deposit of $E_{thr}$: bisection on $V_{thr}$ with 2 ns charge pulses,
    from 1 mV to 0.4 V beyond the CSA baseline."""
    vdd = ctx.param("vdd")
    baseline = csa_baseline(ctx, polarity)

    def fires(vthr: float) -> bool:
        return _fired(_pulse(ctx, polarity, threshold_keV, vthr), vdd)

    return ctx.bisect(
        fires,
        lo=baseline + sign(polarity) * 1e-3,
        hi=baseline + sign(polarity) * THR_WINDOW,
        tol=20e-6,
    )


@measure(unit="eV")
def threshold_energy(ctx: Context, polarity: str = "e", trim_code: int = TRIM_MID) -> float:
    r"""Pixel threshold $E_{thr}$: smallest deposit that fires the pixel at the
    current `vthr` and trim code $k$ (bisection on the charge, 2 eV resolution);
    $E_{thr} = 0$ when the pixel fires without charge (threshold at or below
    the baseline)."""
    vdd = ctx.param("vdd")
    vthr = ctx.param("vthr")

    def fires(energy_eV: float) -> bool:
        return _fired(_pulse(ctx, polarity, energy_eV / 1e3, vthr, trim_code), vdd)

    energy = ctx.bisect(fires, lo=0.0, hi=50e3, tol=2.0)
    if isinstance(energy, Invalid) and fires(0.0):
        return 0.0
    return energy


def calibrated_threshold(ctx: Context, threshold_keV: float, polarity: str) -> Any:
    """Global threshold DAC value for `threshold_keV`, shared by all pixels of the chip."""
    return ctx.need(threshold_dac, threshold_keV=threshold_keV, polarity=polarity, **calibration(ctx))


def threshold_at_code(ctx: Context, threshold_keV: float, polarity: str, code: int) -> Any:
    """This pixel's threshold energy (eV) at trim `code` under the calibrated global threshold."""
    vthr = calibrated_threshold(ctx, threshold_keV, polarity)
    return ctx.need(threshold_energy, polarity=polarity, trim_code=int(code), vthr=vthr)


def codes_by_sensitivity(polarity: str) -> list[int]:
    """Trim codes from the highest pixel threshold to the lowest."""
    codes = list(range(TRIM_MAX + 1))
    return codes if sign(polarity) > 0 else codes[::-1]


def equalized_code(ctx: Context, threshold_keV: float, polarity: str) -> int:
    """Test-pulse equalization of one pixel at the calibrated global threshold.

    Pulses of exactly the target energy fire the pixel from some trim code on
    (in `codes_by_sensitivity` order); binary search finds that code, and the
    code just before it is the other candidate. The one whose measured
    threshold is closer to the target wins.
    """
    vdd = ctx.param("vdd")
    vthr = calibrated_threshold(ctx, threshold_keV, polarity)
    order = codes_by_sensitivity(polarity)

    def fires(index: int) -> bool:
        return bool(_fired(_pulse(ctx, polarity, threshold_keV, vthr, order[index]), vdd))

    if not fires(len(order) - 1):
        return order[-1]
    lo, hi = -1, len(order) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if fires(mid):
            hi = mid
        else:
            lo = mid
    if lo < 0:
        return order[0]
    target = threshold_keV * 1e3
    return min(
        (order[lo], order[hi]),
        key=lambda code: abs(float(threshold_at_code(ctx, threshold_keV, polarity, code)) - target),
    )


@measure(unit="eV")
def untrimmed_threshold_error(ctx: Context, threshold_keV: float = 3.0, polarity: str = "e") -> float:
    r"""Threshold error before equalization, $E_{thr}(k=16) - E_{target}$, with
    the global $V_{thr}$ calibrated on the nominal pixel."""
    return threshold_at_code(ctx, threshold_keV, polarity, TRIM_MID) - threshold_keV * 1e3


@measure(unit="eV")
def trimmed_threshold_error(ctx: Context, threshold_keV: float = 3.0, polarity: str = "e") -> float:
    r"""Threshold error after test-pulse equalization, $E_{thr}(k^*) - E_{target}$,
    $k^* = \arg\min_k |E_{thr}(k) - E_{target}|$ (binary search on $k$ with
    pulses of $E_{target}$, then the closer of the two bracketing codes)."""
    code = equalized_code(ctx, threshold_keV, polarity)
    return threshold_at_code(ctx, threshold_keV, polarity, code) - threshold_keV * 1e3


@measure(unit="eV")
def trim_coverage(ctx: Context, threshold_keV: float = 3.0, polarity: str = "e") -> float:
    r"""Margin of the target inside the pixel's trim range,
    $\min\left(E_{thr}^{max} - E_{target},\; E_{target} - E_{thr}^{min}\right)$ with the
    extremes at codes 0 and 31; negative means the pixel cannot be equalized."""
    ends = [float(threshold_at_code(ctx, threshold_keV, polarity, code)) for code in (0, TRIM_MAX)]
    target = threshold_keV * 1e3
    return min(max(ends) - target, target - min(ends))


@measure(unit="eV")
def trim_lsb(ctx: Context, threshold_keV: float = 3.0, polarity: str = "e") -> float:
    r"""Mean trim step in energy, $|E_{thr}(0) - E_{thr}(31)|\,/\,31$."""
    low = threshold_at_code(ctx, threshold_keV, polarity, 0)
    high = threshold_at_code(ctx, threshold_keV, polarity, TRIM_MAX)
    return abs(low - high) / TRIM_MAX


# ---------------------------------------------------------------- hits and ToT


def _hit_run(ctx: Context, energy_keV: float, polarity: str, threshold_keV: float):
    vthr = ctx.need(threshold_dac, threshold_keV=threshold_keV, polarity=polarity, **calibration(ctx))
    return _pulse(
        ctx,
        polarity,
        energy_keV,
        vthr,
        tstop=TSTOP_TOT,
        save=("role:csa_out", "role:output"),
    )


@measure(unit="")
def hit(ctx: Context, energy_keV: float = 10.0, polarity: str = "e", threshold_keV: float = 3.0) -> float:
    r"""1 if the output rises after a deposit of $E$ with the threshold DAC set
    for $E_{thr}$, else 0."""
    vdd = ctx.param("vdd")
    run = _hit_run(ctx, energy_keV, polarity, threshold_keV)
    out = run.wave("role:output")
    if out.value_at(t=T_INJ) > vdd / 2:
        return invalid("output already high before the charge arrives (noisy pixel)")
    t_hit = out.crossing(vdd / 2, edge="rising", after=T_INJ)
    if t_hit is None:
        return 0.0
    run.mark_vline(t_hit, "hit", on="role:output")
    return 1.0


@measure(unit="s")
def time_of_arrival(
    ctx: Context, energy_keV: float = 10.0, polarity: str = "e", threshold_keV: float = 3.0
) -> float:
    r"""Discriminator delay $t_{hit} - t_{inj}$ (time walk versus energy)."""
    vdd = ctx.param("vdd")
    run = _hit_run(ctx, energy_keV, polarity, threshold_keV)
    t_hit = run.wave("role:output").crossing(vdd / 2, edge="rising", after=T_INJ)
    if t_hit is None:
        return invalid("no hit")
    run.mark_span(T_INJ, t_hit, f"ToA = {float(t_hit - T_INJ) * 1e9:.1f} ns", on="role:output")
    return t_hit - T_INJ


@measure(unit="s")
def tot(ctx: Context, energy_keV: float = 10.0, polarity: str = "e", threshold_keV: float = 3.0) -> float:
    r"""Time over threshold $t_{fall} - t_{rise}$ of the hit output."""
    vdd = ctx.param("vdd")
    run = _hit_run(ctx, energy_keV, polarity, threshold_keV)
    out = run.wave("role:output")
    t_rise = out.crossing(vdd / 2, edge="rising", after=T_INJ)
    if t_rise is None:
        return invalid("no hit")
    t_fall = out.crossing(vdd / 2, edge="falling", after=t_rise)
    if t_fall is None:
        return invalid(f"output still high at {TSTOP_TOT * 1e9:.0f} ns")
    run.mark_span(t_rise, t_fall, f"ToT = {float(t_fall - t_rise) * 1e9:.0f} ns", on="role:output")
    return t_fall - t_rise


@measure(unit="s")
def tot_min_step(ctx: Context, polarity: str = "e", threshold_keV: float = 3.0) -> float:
    r"""Smallest ToT increase between consecutive energies of the ladder
    4, 5, 7.5, 10, 15, 20, 30, 40 keV; $> 0$ means ToT is monotonic."""
    values = [
        ctx.need(tot, energy_keV=energy, polarity=polarity, threshold_keV=threshold_keV)
        for energy in TOT_KEV
    ]
    return min(later - earlier for earlier, later in zip(values, values[1:]))


# ---------------------------------------------------------------- figures


def _condition_text(row: Any, keys: tuple[str, ...]) -> list[str]:
    parts = []
    for key in keys:
        if key not in row or pd.isna(row[key]):
            continue
        value = row[key]
        if isinstance(value, float):
            value = format_compact(value)
        parts.append(f"{key}={value}")
    return parts


def _polarity_label(polarity: str) -> str:
    return {"e": "electrons", "h": "holes"}.get(str(polarity), str(polarity))


@pulse_amplitude.figure(caption="CSA output pulses (baseline subtracted)")
def _(df: pd.DataFrame, limit, ctx: FigureContext):  # noqa: ARG001
    import matplotlib.pyplot as plt

    groups = list(df.groupby("polarity"))
    fig, axes = plt.subplots(1, len(groups), figsize=(5 * len(groups), 3.6), squeeze=False)
    for ax, (polarity, grp) in zip(axes[0], groups):
        for _, row in grp.sort_values("energy_keV").iterrows():
            waves = ctx.waves_for(row)
            csa = waves["role:csa_out"]
            base = csa.value_at(t=T_INJ)
            ax.plot(csa.x * 1e9, (csa.y - base) * 1e3, label=f"{row['energy_keV']:g} keV")
        ax.set_title(_polarity_label(polarity))
        ax.set_xlabel("Time (ns)")
        ax.set_ylabel("v(csa_out) - baseline (mV)")
        ax.grid(True, alpha=0.3)
        ax.legend(fontsize=7)
    fig.tight_layout()
    return fig


@pulse_amplitude.figure(caption="Gain linearity: amplitude per keV, relative to 5 keV")
def _(df: pd.DataFrame, limit):  # noqa: ARG001
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6, 3.5))
    for polarity, grp in df.groupby("polarity"):
        grp = grp.sort_values("energy_keV")
        energy = grp["energy_keV"].astype(float).to_numpy()
        per_keV = grp["value"].astype(float).to_numpy() / energy
        ax.plot(energy, (per_keV / per_keV[0] - 1) * 100, marker="o", label=_polarity_label(polarity))
    ax.axhline(0, color="black", linewidth=0.8)
    ax.set_xlabel("Deposited energy (keV)")
    ax.set_ylabel("Gain deviation (%)")
    ax.grid(True, alpha=0.3)
    ax.legend()
    return fig


@enc.figure(caption="CSA output noise density (worst case)")
def _(df: pd.DataFrame, limit, ctx: FigureContext):  # noqa: ARG001
    import matplotlib.pyplot as plt

    row = df.loc[df["value"].astype(float).idxmax()]
    density = ctx.waves_for(row)["onoise_spectrum"]
    fig, ax = plt.subplots(figsize=(6, 3.5))
    ax.loglog(density.x, density.y * 1e9)
    ax.set_xlabel("Frequency (Hz)")
    ax.set_ylabel("Output noise (nV/√Hz)")
    title = ", ".join(_condition_text(row, ("polarity", "cdet", "corner", "temperature")))
    ax.set_title(f"{title}: ENC = {float(row['value']):.0f} eV")
    ax.grid(True, which="both", alpha=0.3)
    return fig


@tot.figure(caption="Time over threshold versus energy")
def _(df: pd.DataFrame, limit):  # noqa: ARG001
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6, 3.5))
    for polarity, grp in df.groupby("polarity"):
        grp = grp.sort_values("energy_keV")
        ax.plot(grp["energy_keV"], grp["value"].astype(float) * 1e9, marker="o", label=_polarity_label(polarity))
    ax.set_xlabel("Deposited energy (keV)")
    ax.set_ylabel("ToT (ns)")
    ax.grid(True, alpha=0.3)
    ax.legend()
    return fig


@hit.figure(caption="Hit transients: CSA output and discriminator output")
def _(df: pd.DataFrame, limit, ctx: FigureContext):  # noqa: ARG001
    import matplotlib.pyplot as plt

    fig, (ax0, ax1) = plt.subplots(2, 1, figsize=(7, 5), sharex=True)
    for _, row in df.iterrows():
        waves = ctx.waves_for(row)
        label = ", ".join(_condition_text(row, ("energy_keV", "polarity", "corner", "temperature")))
        ax0.plot(waves["role:csa_out"].x * 1e9, waves["role:csa_out"].y, label=label)
        ax1.plot(waves["role:output"].x * 1e9, waves["role:output"].y, label=label)
    ax0.set_ylabel("v(csa_out) (V)")
    ax1.set_ylabel("v(out) (V)")
    ax1.set_xlabel("Time (ns)")
    for ax in (ax0, ax1):
        ax.grid(True, alpha=0.3)
    ax0.legend(fontsize=7)
    fig.tight_layout()
    return fig


def _threshold_histogram(df: pd.DataFrame, limit, title: str):
    import matplotlib.pyplot as plt

    values = df["value"].astype(float)
    std = float(values.std(ddof=1)) if len(values) > 1 else 0.0
    fig, ax = plt.subplots(figsize=(6, 3.5))
    ax.hist(values, bins=max(5, min(20, len(values))), color="steelblue", edgecolor="white")
    ax.axvline(float(values.mean()), color="black", label=f"mean {values.mean():.0f} eV, σ {std:.0f} eV")
    if limit is not None and limit.unit == "eV":
        for index, edge in enumerate((-limit.value, limit.value)):
            ax.axvline(edge, color="crimson", linestyle="--", label="±σ limit" if index == 0 else None)
    ax.set_xlabel("Threshold error (eV)")
    ax.set_ylabel("Pixels")
    ax.set_title(f"{title} (n = {len(values)})")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8)
    return fig


@untrimmed_threshold_error.figure(caption="Threshold dispersion before trimming")
def _(df: pd.DataFrame, limit):
    return _threshold_histogram(df, limit, "untrimmed")


@trimmed_threshold_error.figure(caption="Threshold dispersion after trimming")
def _(df: pd.DataFrame, limit):
    return _threshold_histogram(df, limit, "trimmed")
