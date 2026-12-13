import json
from typing import Any

import pandas as pd

from averif import Context, FigureContext, invalid, measure


def _first_sim(sims: Any) -> str:
    if isinstance(sims, str):
        sims = json.loads(sims)
    return str(list(sims)[0])


def _marks_list(marks: Any) -> list[dict]:
    if marks is None:
        return []
    if isinstance(marks, str):
        return list(json.loads(marks))
    return list(marks)


@measure(unit="V")
def input_offset(ctx: Context) -> float:
    """Input-referred offset voltage $V_{os}$ found by bisection on decision polarity."""
    vdd = ctx.param("vdd")

    def trips_high(vos_trial: float) -> bool:
        run = ctx.sim(
            "tran_strobe",
            params={"vos": vos_trial, "tstop": "1.2n"},
            save=["role:output_p"],
        )
        return run.wave("role:output_p").value_at(t="1.15n") > vdd / 2

    # Wide bracket for IHP mismatch tails (ngspice delvto / Spectre mm_vth);
    # 0.5 mV tol is enough for delay/recovery overdrives.
    return ctx.bisect(trips_high, lo="-150m", hi="150m", tol="0.5m")


@input_offset.figure(caption="Input-offset distribution (Monte Carlo)")
def _(df: pd.DataFrame, limit):
    import matplotlib.pyplot as plt

    values_mV = df["value"].astype(float) * 1e3
    fig, ax = plt.subplots(figsize=(6, 3.5))
    n = len(values_mV)
    bins = max(5, min(20, n))
    ax.hist(values_mV, bins=bins, color="steelblue", edgecolor="white", alpha=0.9)
    mean = float(values_mV.mean())
    std = float(values_mV.std(ddof=1)) if n > 1 else 0.0
    ax.axvline(mean, color="black", linestyle="-", label=f"mean = {mean:.2f} mV")
    if n > 1:
        ax.axvline(mean - std, color="gray", linestyle=":", label=f"±1σ = {std:.2f} mV")
        ax.axvline(mean + std, color="gray", linestyle=":")
    if limit is not None:
        # O1 limit is on σ(Vos); draw ±limit around 0 as a visual guide.
        lim_mV = abs(float(limit.value) * 1e3)
        ax.axvline(+lim_mV, color="crimson", linestyle="--", label=f"±limit ({limit.display()})")
        ax.axvline(-lim_mV, color="crimson", linestyle="--")
    ax.set_xlabel("Input offset $V_{os}$ (mV)")
    ax.set_ylabel("Count")
    ax.set_title(f"MC samples n = {n}")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8)
    return fig


@input_offset.analytic(title="Offset statistics")
def _(df: pd.DataFrame) -> pd.DataFrame:
    values = df["value"].astype(float)
    n = len(values)
    mean = float(values.mean())
    std = float(values.std(ddof=1)) if n > 1 else float("nan")
    return pd.DataFrame(
        [
            {
                "n": n,
                "mean (mV)": f"{mean * 1e3:.3f}",
                "std (mV)": f"{std * 1e3:.3f}" if n > 1 else "—",
                "min (mV)": f"{float(values.min()) * 1e3:.3f}",
                "max (mV)": f"{float(values.max()) * 1e3:.3f}",
            }
        ]
    )


@measure(unit="s")
def prop_delay(ctx: Context, overdrive: float = 10e-3) -> float:
    """Clock-to-output propagation delay $t_{pd}$ at overdrive above $V_{os}$."""
    vos = ctx.need(input_offset)
    vdd = ctx.param("vdd")

    run = ctx.sim(
        "tran_strobe",
        params={"vos": vos + overdrive, "tstop": "1.5n"},
        save=["role:clock", "role:input_p", "role:input_n", "role:output_p", "role:output_n"],
    )

    clk = run.wave("role:clock")
    vdiff = run.wave("role:output_p") - run.wave("role:output_n")

    t_clk = clk.crossing(vdd / 2, edge="rising")
    t_out = vdiff.crossing(vdd / 2, edge="rising", after=t_clk)
    if t_clk is None or t_out is None:
        return invalid("comparator failed to latch after rising clock edge")

    run.mark_span(t_clk, t_out, label=f"t_pd = {(t_out - t_clk) * 1e12:.1f} ps")
    return t_out - t_clk


@prop_delay.figure(caption="Propagation delay vs. overdrive across PVT corners")
def _(df: pd.DataFrame, limit):
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6, 3.5))
    for corner, grp in df.groupby("corner"):
        grp = grp.sort_values("overdrive")
        ax.plot(grp["overdrive"] * 1e3, grp["value"] * 1e12, marker="o", label=str(corner))
    if limit is not None:
        ax.axhline(limit.value * 1e12, color="crimson", linestyle="--", label=f"Limit ({limit.display()})")
    ax.set_xlabel("Input Overdrive (mV)")
    ax.set_ylabel("Propagation Delay (ps)")
    ax.grid(True, alpha=0.3)
    ax.legend()
    return fig


@prop_delay.figure(caption="Transient strobe response (worst $t_{pd}$)")
def _(df: pd.DataFrame, limit, ctx: FigureContext):  # noqa: ARG001
    import matplotlib.pyplot as plt

    row = df.loc[df["value"].astype(float).idxmax()]
    sim_hash = _first_sim(row["sims"])
    waves = ctx.load_waves(sim_hash)

    clk = waves["role:clock"]
    inp = waves["role:input_p"]
    inn = waves["role:input_n"]
    outp = waves["role:output_p"]
    outn = waves["role:output_n"]
    t_ns = clk.x * 1e9

    corner = row.get("corner", "?")
    overdrive_mV = float(row.get("overdrive", 0.0)) * 1e3
    t_pd_ps = float(row["value"]) * 1e12

    fig, (ax0, ax1) = plt.subplots(2, 1, figsize=(7, 5), sharex=True)
    ax0.plot(t_ns, clk.y, label="clk", color="0.35")
    ax0.plot(t_ns, inp.y, label="inp", color="C0")
    ax0.plot(t_ns, inn.y, label="inn", color="C4")
    ax0.set_ylabel("Input (V)")
    ax0.grid(True, alpha=0.3)
    ax0.legend(loc="upper right", fontsize=8)
    ax0.set_title(f"corner={corner}, overdrive={overdrive_mV:.0f} mV, $t_{{pd}}$={t_pd_ps:.1f} ps")

    ax1.plot(t_ns, outp.y, label="outp", color="C1")
    ax1.plot(t_ns, outn.y, label="outn", color="C2")
    ax1.plot(t_ns, outp.y - outn.y, label="$v_{diff}$", color="C3", linestyle="--")
    for mark in _marks_list(row.get("marks")):
        if mark.get("kind") == "span" and mark.get("x0") is not None and mark.get("x1") is not None:
            ax1.axvspan(mark["x0"] * 1e9, mark["x1"] * 1e9, color="C3", alpha=0.2, label=mark.get("label"))
    ax1.set_xlabel("Time (ns)")
    ax1.set_ylabel("Output (V)")
    ax1.grid(True, alpha=0.3)
    ax1.legend(loc="upper right", fontsize=8)
    fig.tight_layout()
    return fig


@prop_delay.analytic(title="Corner sensitivity summary")
def _(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for corner, grp in df.groupby("corner"):
        grp = grp.sort_values("overdrive")
        t_min = float(grp["value"].min() * 1e12)
        t_max = float(grp["value"].max() * 1e12)
        span_mV = float((grp["overdrive"].max() - grp["overdrive"].min()) * 1e3) or 1.0
        slope = (t_max - t_min) / span_mV
        rows.append(
            {
                "Corner": corner,
                "Best (ps)": f"{t_min:.1f}",
                "Worst (ps)": f"{t_max:.1f}",
                "Sensitivity (ps/mV)": f"{slope:.2f}",
            }
        )
    return pd.DataFrame(rows)


@measure(unit="s")
def overdrive_recovery(
    ctx: Context,
    sat_overdrive: float = 0.5,
    small_overdrive: float = 10e-3,
) -> float:
    """Recovery propagation delay $t_{rec}$ on cycle 2 after opposite saturation on cycle 1."""
    vos = ctx.need(input_offset)
    vdd = ctx.param("vdd")

    run = ctx.sim(
        "tran_recovery",
        params={
            "vos_sat": vos - sat_overdrive,
            "vos_small": vos + small_overdrive,
            "tstop": "2.5n",
        },
        save=["role:clock", "role:input_p", "role:input_n", "role:output_p", "role:output_n"],
    )

    clk = run.wave("role:clock")
    vdiff = run.wave("role:output_p") - run.wave("role:output_n")

    t_clk2 = clk.crossing(vdd / 2, edge="rising", occurrence=2)
    t_out2 = vdiff.crossing(vdd / 2, edge="rising", after=t_clk2)
    if t_clk2 is None or t_out2 is None:
        return invalid("comparator failed to recover on second clock cycle")

    run.mark_span(t_clk2, t_out2, label=f"t_rec = {(t_out2 - t_clk2) * 1e12:.1f} ps")
    return t_out2 - t_clk2


@overdrive_recovery.figure(caption="Recovery transient (worst $t_{rec}$)")
def _(df: pd.DataFrame, limit, ctx: FigureContext):  # noqa: ARG001
    import matplotlib.pyplot as plt

    row = df.loc[df["value"].astype(float).idxmax()]
    waves = ctx.load_waves(_first_sim(row["sims"]))

    clk = waves["role:clock"]
    inp = waves["role:input_p"]
    inn = waves["role:input_n"]
    outp = waves["role:output_p"]
    outn = waves["role:output_n"]
    t_ns = clk.x * 1e9
    corner = row.get("corner", "?")
    t_rec_ps = float(row["value"]) * 1e12

    fig, (ax0, ax1) = plt.subplots(2, 1, figsize=(7, 5), sharex=True)
    ax0.plot(t_ns, clk.y, label="clk", color="0.35")
    ax0.plot(t_ns, inp.y, label="inp", color="C0")
    ax0.plot(t_ns, inn.y, label="inn", color="C4")
    ax0.set_ylabel("Input (V)")
    ax0.grid(True, alpha=0.3)
    ax0.legend(loc="upper right", fontsize=8)
    ax0.set_title(f"corner={corner}, $t_{{rec}}$={t_rec_ps:.1f} ps")

    ax1.plot(t_ns, outp.y, label="outp", color="C1")
    ax1.plot(t_ns, outn.y, label="outn", color="C2")
    ax1.plot(t_ns, outp.y - outn.y, label="$v_{diff}$", color="C3", linestyle="--")
    for mark in _marks_list(row.get("marks")):
        if mark.get("kind") == "span" and mark.get("x0") is not None and mark.get("x1") is not None:
            ax1.axvspan(mark["x0"] * 1e9, mark["x1"] * 1e9, color="C3", alpha=0.2, label=mark.get("label"))
    ax1.set_xlabel("Time (ns)")
    ax1.set_ylabel("Output (V)")
    ax1.grid(True, alpha=0.3)
    ax1.legend(loc="upper right", fontsize=8)
    fig.tight_layout()
    return fig
