"""Timing measures for the CMOS inverter demo.

Three linear @measure functions over one shared transient run (100 ps input
edges, CL = 20 fF, VDD = 1.8 V from design.toml). Marks on the output wave
show exactly what was measured; the T1 and T2 @figure plots each zoom on a
single output edge (IN/OUT across corners, per-corner 10%/90% lines, times in legend).
"""

from __future__ import annotations

import pandas as pd

from averif import Context, FigureContext, invalid, measure


def _style_ax(ax) -> None:
    ax.grid(True, which="both", alpha=0.25, linewidth=0.6)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


@measure(unit="s")
def rise_time(ctx: Context) -> float:
    r"""Output rise time $t_r = t_{90\%} - t_{10\%}$ of the first rising output edge."""
    vdd = ctx.param("vdd")
    run = ctx.sim("tran", save=["role:input", "role:output"])
    out = run.wave("role:output")
    t10 = out.crossing(0.1 * vdd, edge="rising")
    t90 = out.crossing(0.9 * vdd, edge="rising", after=t10)
    if t10 is None or t90 is None:
        return invalid("output never rises through 10%..90% of VDD")
    run.mark_hline(0.1 * vdd, label="10% VDD", on="role:output")
    run.mark_hline(0.9 * vdd, label="90% VDD", on="role:output")
    run.mark_span(t10, t90, label=f"tr = {float(t90 - t10) * 1e12:.1f} ps", on="role:output")
    return t90 - t10


@measure(unit="s")
def fall_time(ctx: Context) -> float:
    r"""Output fall time $t_f = t_{10\%} - t_{90\%}$ of the first falling output edge."""
    vdd = ctx.param("vdd")
    run = ctx.sim("tran", save=["role:input", "role:output"])
    out = run.wave("role:output")
    t90 = out.crossing(0.9 * vdd, edge="falling")
    t10 = out.crossing(0.1 * vdd, edge="falling", after=t90)
    if t10 is None or t90 is None:
        return invalid("output never falls through 90%..10% of VDD")
    run.mark_hline(0.9 * vdd, label="90% VDD", on="role:output")
    run.mark_hline(0.1 * vdd, label="10% VDD", on="role:output")
    run.mark_span(t90, t10, label=f"tf = {float(t10 - t90) * 1e12:.1f} ps", on="role:output")
    return t10 - t90


@measure(unit="s")
def propagation_delay(ctx: Context) -> float:
    r"""Propagation delay $t_{pd} = \max(t_{PHL}, t_{PLH})$ at the 50% crossings (worst edge, so a limit on $t_{pd}$ covers both edges individually)."""
    vdd = ctx.param("vdd")
    run = ctx.sim("tran", save=["role:input", "role:output"])
    inp = run.wave("role:input")
    out = run.wave("role:output")

    t_in_rise = inp.crossing(0.5 * vdd, edge="rising")
    t_out_fall = out.crossing(0.5 * vdd, edge="falling", after=t_in_rise)
    t_in_fall = inp.crossing(0.5 * vdd, edge="falling", after=t_in_rise)
    t_out_rise = out.crossing(0.5 * vdd, edge="rising", after=t_in_fall)
    if any(t is None for t in (t_in_rise, t_out_fall, t_in_fall, t_out_rise)):
        return invalid("missing 50% crossing for input or output")

    t_phl = t_out_fall - t_in_rise
    t_plh = t_out_rise - t_in_fall
    run.mark_span(t_in_rise, t_out_fall, label=f"tPHL = {float(t_phl) * 1e12:.1f} ps", on="role:output")
    run.mark_span(t_in_fall, t_out_rise, label=f"tPLH = {float(t_plh) * 1e12:.1f} ps", on="role:output")
    return max(t_phl, t_plh)


def _transition_figure(df: pd.DataFrame, limit, ctx: FigureContext, edge: str, name: str):
    """Zoomed single-edge plot: IN vs OUT per corner, colored 10%/90% lines, times in legend."""
    import matplotlib.pyplot as plt

    vdd = 1.8  # design.toml [parameters] vdd; figure context has no param access
    worst_idx = df["value"].astype(float).idxmax()
    worst = df.loc[worst_idx]
    vin = ctx.waves_for(worst)["role:input"]

    def _edges(wave):
        """(t10, t90) in seconds for this edge direction; None entries if missing."""
        if edge == "rising":
            t10 = wave.crossing(0.1 * vdd, edge="rising")
            return t10, wave.crossing(0.9 * vdd, edge="rising", after=t10)
        t90 = wave.crossing(0.9 * vdd, edge="falling")
        return wave.crossing(0.1 * vdd, edge="falling", after=t90), t90

    fig, ax = plt.subplots(figsize=(7.6, 4.4))
    colors = {"tt": "#1f77b4", "ss": "#d62728", "ff": "#2ca02c"}
    lo_all, hi_all = [], []
    for _, row in df.iterrows():
        w = ctx.waves_for(row)
        corner = str(row.get("corner", "?"))
        color = colors.get(corner, "0.35")
        is_worst = row.name == worst_idx
        value_ps = float(row["value"]) * 1e12
        ax.plot(
            w["role:output"].x * 1e12,
            w["role:output"].y,
            color=color,
            linewidth=2.4 if is_worst else 1.5,
            alpha=1.0 if is_worst else 0.8,
            label=f"OUT {corner} — {name} = {value_ps:.0f} ps",
        )
        # Colored vertical lines at this corner's crossings: dashed = 10%, solid = 90%.
        t10, t90 = _edges(w["role:output"])
        for t_mark, style in ((t10, "--"), (t90, "-")):
            if t_mark is not None:
                ax.axvline(float(t_mark) * 1e12, color=color, linestyle=style,
                           linewidth=1.1, alpha=0.75)
        lo_all += [float(t) * 1e12 for t in (t10, t90) if t is not None]
    ax.plot(vin.x * 1e12, vin.y, color="0.35", linestyle="--", linewidth=1.5, label="IN")

    if lo_all:
        x0, x1 = max(0.0, min(lo_all) - 170), max(lo_all) + 170
        for level, label in ((0.1 * vdd, "10%"), (0.9 * vdd, "90%")):
            ax.axhline(level, color="0.55", linestyle=":", linewidth=1.0)
            ax.annotate(label, xy=(x0 + 6, level + 0.045), ha="left",
                        fontsize=9, color="0.35")
        ax.set_xlim(x0, x1)
    ax.set_ylim(-0.12 * vdd, 1.04 * vdd)
    ax.set_xlabel("Time (ps)")
    ax.set_ylabel("Voltage (V)")
    worst_ps = float(worst["value"]) * 1e12
    worst_corner = str(worst.get("corner", "?"))
    limit_ps = float(limit.value) * 1e12 if limit is not None and getattr(limit, "value", None) is not None else None
    title = f"Output {name} (worst corner {worst_corner}: {worst_ps:.0f} ps"
    if limit_ps is not None:
        sign = "<" if worst_ps < limit_ps else ">" if worst_ps > limit_ps else "="
        title += f" {sign} {limit_ps:.0f} ps limit"
    ax.set_title(title + ", CL = 20 fF)")
    ax.legend(loc="upper right", bbox_to_anchor=(0.99, 0.94), fontsize=10, frameon=True, facecolor="white", framealpha=0.9, edgecolor="0.8")
    _style_ax(ax)
    fig.tight_layout()
    return fig


@rise_time.figure(caption="Output rising edge zoomed: IN vs OUT across corners, per-corner 10%/90% lines and rise times")
def _(df: pd.DataFrame, limit, ctx: FigureContext):
    return _transition_figure(df, limit, ctx, edge="rising", name="rise")


@fall_time.figure(caption="Output falling edge zoomed: IN vs OUT across corners, per-corner 90%/10% lines and fall times")
def _(df: pd.DataFrame, limit, ctx: FigureContext):
    return _transition_figure(df, limit, ctx, edge="falling", name="fall")
