"""Custom measures, figures, and analytics for the full-flow 5T OTA example.

Most requirements use ``averif.lib`` directly. This file adds:
- ``open_loop_dc_gain`` / ``open_loop_output_noise``: thin wrappers over ``averif.lib``
  so rich Bode and noise-density ``@figure`` plots attach cleanly to the scorecard.
- ``output_swing``: DC transfer sweep span (``.dc`` analysis) with transfer curve plot.
- ``input_offset``: bisection-based DC offset with Monte Carlo distribution plot & stats.
- ``step_delay_after_vos``: closed-loop step delay conditioned on ``ctx.need(input_offset)``
  with an overlaid transient ``@figure`` using ``ctx.waves_for(row)`` and an ``@analytic`` table.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from averif import Context, FigureContext, Invalid, invalid, lib, measure
from averif.measure import TraceWave


def _style_ax(ax) -> None:
    ax.grid(True, which="both", alpha=0.25, linestyle="-", linewidth=0.6)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


# ------------------------------------------------------------------ AC gain + Bode figure


@measure(unit="dB")
def open_loop_dc_gain(
    ctx: Context,
    out: str = "role:output",
    in_p: str = "role:input_p",
    in_n: str | None = "role:input_n",
) -> float:
    r"""Open-loop DC gain $A_0 = 20\log_{10}|V_{out}/(V_{in,p}-V_{in,n})|$ at 1 Hz (delegates to ``averif.lib.dc_gain``)."""
    return lib.dc_gain(ctx, out=out, in_p=in_p, in_n=in_n)


@open_loop_dc_gain.figure(caption="Open-loop AC Bode response across temperature and load capacitance")
def _(df: pd.DataFrame, limit, ctx: FigureContext):
    import matplotlib.pyplot as plt

    fig, (ax_mag, ax_ph) = plt.subplots(
        2, 1, figsize=(7.2, 5.2), sharex=True, gridspec_kw={"height_ratios": [1.3, 1.0]}
    )
    cmap = plt.get_cmap("tab10")
    ordered = df.sort_values(by=[c for c in ("cload", "temperature") if c in df.columns])

    for idx, (_, row) in enumerate(ordered.iterrows()):
        waves = ctx.waves_for(row)
        vout = waves["role:output"]
        vin_p = waves.get("role:input_p")
        vin_n = waves.get("role:input_n")
        freq = vout.x
        if vin_p is not None:
            vp = vin_p.y * np.exp(1j * np.deg2rad(vin_p.phase if vin_p.phase is not None else 0.0))
            vn = (
                vin_n.y * np.exp(1j * np.deg2rad(vin_n.phase if vin_n.phase is not None else 0.0))
                if vin_n is not None
                else 0.0
            )
            vo = vout.y * np.exp(1j * np.deg2rad(vout.phase if vout.phase is not None else 0.0))
            tf = vo / (vp - vn)
            mag_db = 20.0 * np.log10(np.maximum(np.abs(tf), 1e-18))
            ph_deg = np.rad2deg(np.unwrap(np.angle(tf)))
        else:
            mag_db = 20.0 * np.log10(np.maximum(vout.y, 1e-18))
            ph_deg = vout.phase if vout.phase is not None else np.zeros_like(freq)

        temp = row.get("temperature")
        cl = row.get("cload")
        lbl_parts = []
        if pd.notna(temp):
            lbl_parts.append(f"T={float(temp):g} °C")
        if pd.notna(cl):
            lbl_parts.append(f"CL={float(cl) * 1e12:g} pF")
        label = ", ".join(lbl_parts) or str(row.get("corner", "tt"))
        color = cmap(idx % 10)
        ax_mag.semilogx(freq, mag_db, color=color, linewidth=1.6, label=label)
        ax_ph.semilogx(freq, ph_deg, color=color, linewidth=1.4, label=label)

    if limit is not None and getattr(limit, "value", None) is not None:
        ax_mag.axhline(
            float(limit.value),
            color="crimson",
            linestyle="--",
            linewidth=1.2,
            label=f"Spec min ({float(limit.value):.0f} dB)",
        )
    ax_mag.axhline(0.0, color="0.45", linestyle=":", linewidth=1.0)
    ax_mag.set_ylabel("Magnitude (dB)")
    ax_mag.set_title("Open-Loop AC Frequency Response (G1)")
    ax_mag.legend(fontsize=8, ncol=2, loc="lower left", framealpha=0.9)
    _style_ax(ax_mag)

    ax_ph.set_xlabel("Frequency (Hz)")
    ax_ph.set_ylabel("Phase (deg)")
    ax_ph.set_ylim(-190, 20)
    ax_ph.set_yticks([0, -45, -90, -135, -180])
    _style_ax(ax_ph)

    fig.tight_layout()
    return fig


@open_loop_dc_gain.analytic(title="Open-loop DC gain across temperature and load")
def _(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    ordered = df.sort_values(by=[c for c in ("cload", "temperature") if c in df.columns])
    for _, row in ordered.iterrows():
        rows.append(
            {
                "Corner": str(row.get("corner", "tt")),
                "Temp (°C)": f"{float(row['temperature']):g}" if pd.notna(row.get("temperature")) else "—",
                "Cload (pF)": f"{float(row['cload']) * 1e12:g}" if pd.notna(row.get("cload")) else "—",
                "DC Gain (dB)": f"{float(row['value']):.2f}",
            }
        )
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ Noise density figure


@measure(unit="V")
def open_loop_output_noise(
    ctx: Context,
    spectrum: str = "onoise_spectrum",
    analysis: str = "noise",
) -> float:
    r"""Integrated open-loop RMS output noise $\sqrt{\int S_{v,out}(f)\,df}$ (delegates to ``averif.lib.integrated_noise``)."""
    return lib.integrated_noise(ctx, spectrum=spectrum, analysis=analysis)


@open_loop_output_noise.figure(caption="Output noise spectral density and cumulative integrated RMS noise")
def _(df: pd.DataFrame, limit, ctx: FigureContext):
    import matplotlib.pyplot as plt

    row = df.loc[df["value"].astype(float).idxmax()]
    waves = ctx.waves_for(row)
    spec_wave = waves["onoise_spectrum"]
    freq = np.asarray(spec_wave.x, dtype=float)
    psd_v_rthz = np.asarray(spec_wave.y, dtype=float)
    df_step = np.diff(freq)
    psd2 = psd_v_rthz**2
    cum_var = np.concatenate([[0.0], np.cumsum(0.5 * (psd2[:-1] + psd2[1:]) * df_step)])
    cum_rms_mv = np.sqrt(np.maximum(cum_var, 0.0)) * 1e3

    fig, ax1 = plt.subplots(figsize=(7.2, 3.8))
    ax1.loglog(freq, psd_v_rthz * 1e9, color="#1f77b4", linewidth=1.8, label="Output noise density (nV/√Hz)")
    ax1.fill_between(freq, psd_v_rthz * 1e9, alpha=0.14, color="#1f77b4")
    ax1.set_xlabel("Frequency (Hz)")
    ax1.set_ylabel("Noise Density (nV/√Hz)", color="#1f77b4")
    ax1.tick_params(axis="y", labelcolor="#1f77b4")
    _style_ax(ax1)

    ax2 = ax1.twinx()
    ax2.semilogx(
        freq,
        cum_rms_mv,
        color="#d95f02",
        linewidth=1.8,
        label=f"Cumulative RMS ({float(row['value']) * 1e3:.2f} mVrms)",
    )
    if limit is not None and getattr(limit, "value", None) is not None:
        lim_mv = float(limit.value) * 1e3
        ax2.axhline(lim_mv, color="crimson", linestyle="--", linewidth=1.2, label=f"Spec max ({lim_mv:g} mVrms)")
    ax2.set_ylabel("Cumulative RMS Noise (mVrms)", color="#d95f02")
    ax2.tick_params(axis="y", labelcolor="#d95f02")
    ax2.spines["top"].set_visible(False)

    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax1.legend(h1 + h2, l1 + l2, loc="upper right", fontsize=8.5, framealpha=0.9)
    ax1.set_title(f"Open-Loop Output Noise (N1, corner={row.get('corner', 'tt')})")
    fig.tight_layout()
    return fig


# ------------------------------------------------------------------ DC transfer swing + figure


@measure(unit="V")
def output_swing(ctx: Context, out: str = "role:output", analysis: str = "dc_xfer") -> float:
    r"""Open-loop DC output swing $\Delta V_{out} = \max(V_{out}) - \min(V_{out})$ across the DC sweep."""
    run = ctx.sim(analysis, save=[out])
    wave = run.wave(out)
    lo = wave.min()
    hi = wave.max()
    run.mark_hline(lo, label=f"Vmin = {float(lo):.3f} V", on=out)
    run.mark_hline(hi, label=f"Vmax = {float(hi):.3f} V", on=out)
    return hi - lo


@output_swing.figure(caption="Open-loop DC transfer characteristic and output voltage swing")
def _(df: pd.DataFrame, limit, ctx: FigureContext):  # noqa: ARG001
    import matplotlib.pyplot as plt

    row = df.iloc[0]
    wave = ctx.waves_for(row)["role:output"]
    vin = wave.x
    vout = wave.y
    vmin = float(np.min(vout))
    vmax = float(np.max(vout))
    swing = vmax - vmin

    fig, ax = plt.subplots(figsize=(6.8, 3.6))
    ax.plot(vin * 1e3, vout, color="#1f77b4", linewidth=2.0, label="Vout(Vinp)")
    ax.axhline(vmax, color="#2ca02c", linestyle="--", linewidth=1.1, label=f"Vmax = {vmax:.3f} V")
    ax.axhline(vmin, color="#ff7f0e", linestyle="--", linewidth=1.1, label=f"Vmin = {vmin:.3f} V")
    ax.axhspan(vmin, vmax, color="#2ca02c", alpha=0.07)
    ax.annotate(
        f"ΔVout = {swing:.3f} V",
        xy=(float(np.median(vin)) * 1e3, 0.5 * (vmin + vmax)),
        xytext=(float(np.median(vin)) * 1e3 + 22.0, 0.5 * (vmin + vmax)),
        arrowprops={"arrowstyle": "->", "color": "0.35"},
        fontsize=9,
        fontweight="bold",
        bbox={"boxstyle": "round,pad=0.3", "fc": "white", "ec": "0.75"},
    )
    ax.set_xlabel("Input Voltage Vinp (mV)  [Vinn = 900 mV]")
    ax.set_ylabel("Output Voltage Vout (V)")
    ax.set_title(f"Open-Loop DC Transfer Characteristic (DC1, corner={row.get('corner', 'tt')})")
    ax.legend(loc="lower right", fontsize=8.5, framealpha=0.9)
    _style_ax(ax)
    fig.tight_layout()
    return fig


# ------------------------------------------------------------------ Offset bisection + MC histogram


@measure(unit="V")
def input_offset(ctx: Context) -> float:
    r"""Input-referred DC offset $V_{os}$ where open-loop $V_{out} = V_{cm}$, found by bisection."""
    vcm = ctx.param("vcm")

    def ends_above(vos_trial: float) -> bool:
        run = ctx.sim("dcop", params={"vos": vos_trial}, save=["role:output"])
        wave = run.wave("role:output")
        if isinstance(wave, TraceWave):
            return True
        return float(wave.y[-1]) >= float(vcm)

    found = ctx.bisect(ends_above, lo="-60m", hi="60m", tol="0.2m")
    if isinstance(found, Invalid):
        return found
    run = ctx.sim("dcop", params={"vos": found}, save=["role:output"])
    run.mark_hline(vcm, label=f"Vos = {float(found) * 1e3:.2f} mV", on="role:output")
    return found


@input_offset.figure(caption="Monte Carlo input-referred offset distribution (local Vth mismatch)")
def _(df: pd.DataFrame, limit, ctx: FigureContext):  # noqa: ARG001
    import matplotlib.pyplot as plt

    vals_mv = df["value"].astype(float).to_numpy() * 1e3
    if len(vals_mv) == 0:
        return None
    mu = float(np.mean(vals_mv))
    sigma = float(np.std(vals_mv, ddof=1)) if len(vals_mv) > 1 else 0.0

    fig, ax = plt.subplots(figsize=(6.8, 3.6))
    bins = min(max(len(vals_mv) // 2, 5), 15)
    ax.hist(vals_mv, bins=bins, color="#4c78a8", alpha=0.72, edgecolor="white", linewidth=1.0, label="MC samples")
    ax.plot(vals_mv, np.full_like(vals_mv, 0.08), "|", color="#1b3b6f", markersize=14, markeredgewidth=1.8)
    ax.axvline(mu, color="#1b3b6f", linewidth=1.8, label=f"Mean μ = {mu:+.2f} mV")
    if sigma > 0:
        ax.axvspan(mu - sigma, mu + sigma, color="#f58518", alpha=0.18, label=f"±1σ (σ = {sigma:.2f} mV)")
    if limit is not None and getattr(limit, "value", None) is not None:
        lim_mv = float(limit.value) * 1e3
        ax.axvline(mu + lim_mv, color="crimson", linestyle="--", linewidth=1.2, label=f"1σ spec limit ({lim_mv:g} mV)")
        ax.axvline(mu - lim_mv, color="crimson", linestyle="--", linewidth=1.2)
    ax.set_xlabel("Input-Referred Offset Vos (mV)")
    ax.set_ylabel("Sample Count")
    ax.yaxis.set_major_locator(plt.MaxNLocator(integer=True))
    ax.set_title(f"Monte Carlo Input Offset Spread (O1, N={len(vals_mv)} mismatch samples)")
    ax.legend(fontsize=8.5, framealpha=0.9)
    _style_ax(ax)
    fig.tight_layout()
    return fig


@input_offset.analytic(title="Monte Carlo input offset statistics")
def _(df: pd.DataFrame) -> pd.DataFrame:
    vals_mv = df["value"].astype(float).to_numpy() * 1e3
    sigma = float(np.std(vals_mv, ddof=1)) if len(vals_mv) > 1 else 0.0
    return pd.DataFrame(
        [
            {
                "Samples": len(vals_mv),
                "Mean (mV)": f"{float(np.mean(vals_mv)):+.2f}",
                "Std 1σ (mV)": f"{sigma:.2f}",
                "Min (mV)": f"{float(np.min(vals_mv)):+.2f}",
                "Max (mV)": f"{float(np.max(vals_mv)):+.2f}",
            }
        ]
    )


# ------------------------------------------------------------------ Transient step delay + figure


@measure(unit="s")
def step_delay_after_vos(ctx: Context) -> float:
    r"""Unity-gain 50% step delay $t_d = t_{out,50\%} - t_{in,50\%}$ with DC offset $V_{os}$ pre-compensated."""
    vos = ctx.need(input_offset)
    run = ctx.sim("tran", params={"vos": vos}, save=["role:input_p", "role:output"])
    inp = run.wave("role:input_p")
    out = run.wave("role:output")
    if isinstance(inp, TraceWave) or isinstance(out, TraceWave):
        t_in = inp.crossing(0.0, edge="rising")
        t_out = out.crossing(0.0, edge="rising", after=t_in)
        run.mark_span(t_in, t_out, label="td", on="role:output")
        return t_out - t_in
    in_mid = 0.5 * (float(inp.min()) + float(inp.max()))
    out_mid = 0.5 * (float(out.min()) + float(out.max()))
    t_in = inp.crossing(in_mid, edge="rising")
    t_out = out.crossing(out_mid, edge="rising", after=t_in)
    if t_in is None or t_out is None:
        return invalid("step response did not cross mid-swing")
    delay_s = float(t_out - t_in)
    run.mark_span(t_in, t_out, label=f"td = {delay_s * 1e9:.2f} ns", on="role:output")
    return delay_s


@step_delay_after_vos.figure(caption="Unity-gain transient step response across corners (offset-compensated)")
def _(df: pd.DataFrame, limit, ctx: FigureContext):  # noqa: ARG001
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(7.0, 3.8))
    colors = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd"]
    plotted_in = False
    worst_idx = df["value"].astype(float).idxmax()

    for idx, (row_idx, row) in enumerate(df.iterrows()):
        waves = ctx.waves_for(row)
        inp = waves["role:input_p"]
        out = waves["role:output"]
        if not plotted_in:
            ax.plot(inp.x * 1e9, inp.y, label="inp (step)", linestyle="--", color="0.35", linewidth=1.4)
            plotted_in = True
        corner = str(row.get("corner", "?"))
        td_ns = float(row["value"]) * 1e9
        lw = 2.2 if row_idx == worst_idx else 1.5
        ax.plot(
            out.x * 1e9,
            out.y,
            label=f"out ({corner}, td = {td_ns:.2f} ns)",
            color=colors[idx % len(colors)],
            linewidth=lw,
        )

    ax.set_xlim(30, 220)
    ax.set_xlabel("Time (ns)")
    ax.set_ylabel("Voltage (V)")
    ax.set_title("Unity-Gain Step Response After Vos Compensation (D1)")
    ax.legend(loc="lower right", fontsize=8.5, framealpha=0.9)
    _style_ax(ax)
    fig.tight_layout()
    return fig


@step_delay_after_vos.analytic(title="Step delay summary by corner")
def _(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for corner, grp in df.groupby("corner"):
        vals_ns = grp["value"].astype(float) * 1e9
        rows.append(
            {
                "Corner": str(corner),
                "Min (ns)": f"{vals_ns.min():.2f}",
                "Max (ns)": f"{vals_ns.max():.2f}",
            }
        )
    return pd.DataFrame(rows)
