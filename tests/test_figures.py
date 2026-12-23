"""Measure-attached figures render into scorecard assets/."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from averif.figures import render_figures
from averif.measure import measure
from averif.report import attach_figures, build_scorecard, render_markdown
from averif.spec import Check, lt


@measure(unit="s")
def demo_delay(ctx, overdrive: float = 0.01) -> float:  # noqa: ARG001
    return float(overdrive) * 5e-9


@demo_delay.figure(caption="Delay vs overdrive")
def _(df: pd.DataFrame, limit):
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots()
    ax.plot(df["overdrive"], df["value"], marker="o")
    if limit is not None:
        ax.axhline(limit.value, linestyle="--")
    return fig


@demo_delay.analytic(title="Summary")
def _(df: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame([{"n": len(df), "max_ps": f"{df['value'].max() * 1e12:.1f}"}])


@demo_delay.figure(caption="Delay with context")
def _(df: pd.DataFrame, limit, ctx):  # noqa: ARG001
    import matplotlib.pyplot as plt

    assert ctx.directory is not None
    fig, ax = plt.subplots()
    ax.plot(df["overdrive"], df["value"])
    return fig


def test_render_figures_writes_png_and_analytic(tmp_path: Path):
    pytest.importorskip("matplotlib")
    directory = tmp_path / "inv"
    directory.mkdir()
    frame = pd.DataFrame(
        [
            {"check": "C1", "status": "ok", "value": 50e-12, "cond.corner": "tt", "cond.overdrive": 0.01},
            {"check": "C1", "status": "ok", "value": 80e-12, "cond.corner": "tt", "cond.overdrive": 0.02},
            {"check": "C1", "status": "ok", "value": 40e-12, "cond.corner": "ff", "cond.overdrive": 0.01},
        ]
    )
    parquet = directory / "results.parquet"
    frame.to_parquet(parquet, index=False)

    check = Check(
        id="C1",
        text="delay",
        measure=demo_delay,
        limit=lt("100ps"),
    )
    artifacts = render_figures(directory, checks=[check], results_path=parquet)
    kinds = {item["kind"] for item in artifacts}
    assert "figure" in kinds
    assert "analytic" in kinds
    png = directory / "assets" / "C1_delay_vs_overdrive.png"
    assert png.is_file()
    assert png.stat().st_size > 0

    document = build_scorecard(
        invocation="inv",
        project="p",
        design_name="d",
        design_hash="h",
        parameters={},
        summarized=[
            {
                "id": "C1",
                "text": "delay",
                "status": "PASS",
                "display_value": "80 ps",
                "limit": "< 100ps",
                "margin_pct": 20.0,
                "simulator": "fake",
                "worst_condition": {},
            }
        ],
        verdict="PASS",
        engine="fake",
        git_commit="",
        git_dirty=False,
        n_simulated=0,
    )
    document = attach_figures(document, artifacts)
    md = render_markdown(document)
    assert "## Figures" in md
    assert "assets/C1_delay_vs_overdrive.png" in md
    assert "Corner sensitivity" not in md  # different title
    assert "Summary" in md


def test_plot_false_suppresses_figures_but_keeps_analytics(tmp_path: Path):
    directory = tmp_path / "inv"
    directory.mkdir()
    frame = pd.DataFrame(
        [
            {"check": "C1", "status": "ok", "value": 50e-12, "cond.corner": "tt", "cond.overdrive": 0.01},
            {"check": "C1", "status": "ok", "value": 80e-12, "cond.corner": "tt", "cond.overdrive": 0.02},
        ]
    )
    parquet = directory / "results.parquet"
    frame.to_parquet(parquet, index=False)

    check = Check(
        id="C1",
        text="delay",
        measure=demo_delay,
        limit=lt("100ps"),
        plot=False,
    )
    artifacts = render_figures(directory, checks=[check], results_path=parquet)
    assert [item["kind"] for item in artifacts] == ["analytic"]
    assert not (directory / "assets").exists()
