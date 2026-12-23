"""Render measure-attached figures/analytics into invocation assets/."""

from __future__ import annotations

import inspect
import json
import math
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from averif.measure import AnalyticDef, FigureDef, Wave, _log_spaced
from averif.sim import create_adapter
from averif.spec import Check
from averif.store.table import matches_condition, unpack_sims
from averif.store.wave_links import slugify
from averif.units import format_compact, format_display


@dataclass
class FigureContext:
    """Invocation-scoped helpers for measure figures (waveforms, paths)."""

    directory: Path
    check_id: str
    store_path: Path | None = None
    engine_name: str = "fake"
    _wave_cache: dict[str, dict[str, Wave]] = field(default_factory=dict, repr=False)

    @property
    def waves_dir(self) -> Path:
        return self.directory / "waves"

    def sims_for(self, row: Any) -> list[str]:
        """Extract ordered simulation hashes from a ``results.parquet`` row."""
        if isinstance(row, dict) or hasattr(row, "__getitem__"):
            try:
                cell = row["sims"]
            except (KeyError, IndexError, TypeError):
                cell = row
        else:
            cell = row
        return unpack_sims(cell)

    def waves_for(self, row: Any, index: int = 0) -> dict[str, Wave]:
        """Load waveforms for the ``index``-th simulation recorded on ``row``."""
        sims = self.sims_for(row)
        if not sims or index < -len(sims) or index >= len(sims):
            raise FileNotFoundError(
                f"row for {self.check_id} has {len(sims)} sim hash(es); cannot load index {index}"
            )
        mc: int | None = None
        if isinstance(row, dict) or hasattr(row, "__getitem__"):
            try:
                raw_mc = row["cond.mc"]
            except (KeyError, IndexError, TypeError):
                raw_mc = None
            if raw_mc is not None and not (isinstance(raw_mc, float) and np.isnan(raw_mc)):
                try:
                    mc = int(raw_mc)
                except (TypeError, ValueError):
                    mc = None
        return self.load_waves(sims[index], mc=mc)

    def load_waves(self, sim_hash: str, *, mc: int | None = None) -> dict[str, Wave]:
        """Load waveforms for a sim hash from store ``raw/``."""
        cache_key: Any = (sim_hash, mc) if mc is not None else sim_hash
        if cache_key in self._wave_cache:
            return self._wave_cache[cache_key]

        if self.store_path is None:
            raise FileNotFoundError(f"missing wave cache for {sim_hash[:12]} (no store_path)")

        from averif.store.runs import RunStore

        store = RunStore(self.store_path)
        record = store.lookup(sim_hash) or store.record(sim_hash)
        if record is None or not record.has_raw():
            where = str(record.raw_dir) if record is not None else str(store.index_path)
            raise FileNotFoundError(
                f"missing store raw/ for {sim_hash[:12]} under {where} "
                "(gc'd or never simulated)"
            )
        meta: dict[str, Any] = {}
        if record.meta_path.is_file():
            try:
                meta = json.loads(record.meta_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                meta = {}
        save = tuple(meta.get("save") or [])
        resolved = dict(meta.get("resolved") or {})
        if not save:
            raise FileNotFoundError(f"sim {sim_hash[:12]} meta missing save list")
        if not resolved:
            resolved = {token: token.split(":", 1)[-1] if token.startswith("role:") else token for token in save}

        simulator = str(meta.get("simulator") or self.engine_name)
        use_mc = mc if (mc is not None and int(meta.get("mc_chunk_count") or 1) > 1) else None
        waves = _dataset_from_raw(simulator, record.raw_dir, save, resolved, mc=use_mc)
        self._wave_cache[cache_key] = waves
        return waves


def _dataset_from_raw(
    simulator: str,
    raw_dir: Path,
    save: tuple[str, ...] | list[str],
    resolved: dict[str, str],
    *,
    mc: int | None = None,
) -> dict[str, Wave]:
    try:
        adapter = create_adapter(simulator)
    except Exception as exc:
        raise FileNotFoundError(f"cannot load raw/ for simulator {simulator!r}") from exc
    if mc is not None:
        try:
            return adapter.dataset(raw_dir, tuple(save), resolved, mc=mc)
        except TypeError:
            pass
    return adapter.dataset(raw_dir, tuple(save), resolved)


def measure_figures(measure_fn: Callable) -> list[FigureDef]:
    return list(getattr(measure_fn, "_averif_figures", []) or [])


def measure_analytics(measure_fn: Callable) -> list[AnalyticDef]:
    return list(getattr(measure_fn, "_averif_analytics", []) or [])


def render_figures(
    directory: Path,
    *,
    checks: list[Check],
    summarized: list[dict[str, Any]] | None = None,
    results_path: Path | None = None,
    store_path: Path | None = None,
    engine_name: str = "fake",
) -> list[dict[str, Any]]:
    """Render PNGs / analytic tables for checks that have measure figures.

    Returns artifact dicts for embedding in ``scorecard.yaml`` / markdown.
    Matplotlib is a required dependency. A missing import skips figure PNGs
    with a warning (the numeric scorecard is still written).

    Figure callables may be ``(df, limit)`` or ``(df, limit, ctx: FigureContext)``.
    """
    directory = Path(directory)
    results_path = Path(results_path) if results_path is not None else directory / "results.parquet"
    if not results_path.is_file():
        return []

    try:
        frame = pd.read_parquet(results_path)
    except Exception as exc:
        warnings.warn(f"averif figures: could not read {results_path}: {exc}", stacklevel=2)
        return []

    if store_path is None:
        from averif.store.runs import infer_store_root

        store_path = infer_store_root(directory)

    assets = directory / "assets"
    worst = {item["id"]: item.get("worst_condition") for item in summarized or []}
    artifacts: list[dict[str, Any]] = []
    for check in checks:
        df = _check_frame(frame, check.id)
        fig_ctx = FigureContext(
            directory=directory,
            check_id=check.id,
            store_path=store_path,
            engine_name=engine_name,
        )
        if check.plot:
            custom_figs = measure_figures(check.measure)
            for fig_def in custom_figs:
                artifact = _render_figure(assets, check, fig_def, df, fig_ctx)
                if artifact is not None:
                    artifacts.append(artifact)
            if not custom_figs:
                default_df = df
                if check.mc is not None and not df.empty:
                    condition = worst.get(check.id) or {}
                    axes = df.filter(regex=r"^cond\.")
                    default_df = df.loc[[matches_condition(row, condition) for row in axes.to_dict("records")]]
                default_artifact = _render_default_figure(assets, check, default_df, fig_ctx)
                if default_artifact is not None:
                    artifacts.append(default_artifact)
        for analytic_def in measure_analytics(check.measure):
            artifact = _render_analytic(check, analytic_def, df)
            if artifact is not None:
                artifacts.append(artifact)
    return artifacts


def _check_frame(frame: pd.DataFrame, check_id: str) -> pd.DataFrame:
    if "check" not in frame.columns:
        return frame.iloc[0:0].copy()
    subset = frame[(frame["check"] == check_id) & (frame["status"] == "ok")].copy()
    for column in list(subset.columns):
        if column.startswith("cond."):
            short = column[5:]
            if short and short not in subset.columns:
                subset[short] = subset[column]
    return subset


_matplotlib_warned = False


def _pyplot():
    """Import pyplot. Warn once when matplotlib, a required dependency, is missing."""
    global _matplotlib_warned
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        if not _matplotlib_warned:
            _matplotlib_warned = True
            warnings.warn(
                "averif figures: matplotlib is required but not installed; skipping PNGs "
                "(pip install matplotlib)",
                stacklevel=2,
            )
        return None
    return plt


def _render_figure(
    assets: Path,
    check: Check,
    fig_def: FigureDef,
    df: pd.DataFrame,
    fig_ctx: FigureContext,
) -> dict[str, Any] | None:
    plt = _pyplot()
    if plt is None:
        return None

    if df.empty:
        return None
    try:
        fig = _call_figure(fig_def.fn, df, check.limit, fig_ctx)
    except Exception as exc:
        warnings.warn(f"averif figures: {check.id}/{fig_def.slug} failed: {exc}", stacklevel=2)
        return None
    if fig is None:
        return None

    assets.mkdir(parents=True, exist_ok=True)
    filename = f"{check.id}_{fig_def.slug}.png"
    path = assets / filename
    try:
        fig.savefig(path, dpi=120, bbox_inches="tight")
    finally:
        plt.close(fig)
    return {
        "kind": "figure",
        "check": check.id,
        "caption": fig_def.caption,
        "path": f"assets/{filename}",
    }


def _call_figure(fn: Callable, df: pd.DataFrame, limit: Any, fig_ctx: FigureContext):
    params = list(inspect.signature(fn).parameters.values())
    if len(params) >= 3:
        return fn(df, limit, fig_ctx)
    return fn(df, limit)


def _render_analytic(
    check: Check,
    analytic_def: AnalyticDef,
    df: pd.DataFrame,
) -> dict[str, Any] | None:
    if df.empty:
        return None
    try:
        table = analytic_def.fn(df)
    except Exception as exc:
        warnings.warn(f"averif analytics: {check.id}/{analytic_def.slug} failed: {exc}", stacklevel=2)
        return None
    if table is None:
        return None
    if not isinstance(table, pd.DataFrame):
        table = pd.DataFrame(table)
    return {
        "kind": "analytic",
        "check": check.id,
        "title": analytic_def.title,
        "markdown": _dataframe_markdown(table),
    }


def _dataframe_markdown(frame: pd.DataFrame) -> str:
    if frame.empty:
        return "_empty table_"
    columns = [str(col) for col in frame.columns]
    lines = [
        "| " + " | ".join(columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for _, row in frame.iterrows():
        cells = [_cell(row[col]) for col in frame.columns]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _cell(value: Any) -> str:
    text = str(value)
    return text.replace("|", "\\|")


def _worst_row(df: pd.DataFrame, check: Check) -> pd.Series:
    """Pick the worst-case condition row for default waveform plotting."""
    values = [float(v) for v in df["value"]]
    mode = check.worst or (check.limit.inferred_worst() if check.limit else "maxabs")
    if mode == "min":
        pos = int(np.argmin(values))
    elif mode == "max":
        pos = int(np.argmax(values))
    elif mode == "all" and check.limit is not None:
        margins = [check.limit.margin_pct(v) for v in values]
        pos = int(np.argmin(margins))
    else:
        pos = int(np.argmax(np.abs(values)))
    return df.iloc[pos]


def _parse_marks(raw: Any) -> list[dict[str, Any]]:
    if raw is None or (isinstance(raw, float) and math.isnan(raw)):
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    return []


def _condition_caption(row: pd.Series) -> str:
    parts: list[str] = []
    corner = row.get("cond.corner")
    if corner is not None and not (isinstance(corner, float) and math.isnan(corner)) and str(corner).strip():
        parts.append(f"corner={corner}")
    for col in sorted(c for c in row.index if str(c).startswith("cond.") and c not in ("cond.corner", "cond.mc")):
        val = row.get(col)
        if val is None or (isinstance(val, float) and math.isnan(val)):
            continue
        shown = format_compact(float(val)) if isinstance(val, (int, float, np.number)) else str(val)
        parts.append(f"{str(col)[5:]}={shown}")
    mc = row.get("cond.mc")
    if mc is not None and not (isinstance(mc, float) and math.isnan(mc)):
        parts.append(f"mc={int(mc)}")
    return ", ".join(parts)


def _sim_analysis_name(fig_ctx: FigureContext, sim_hash: str) -> str:
    if fig_ctx.store_path is None or not sim_hash:
        return ""
    from averif.store.runs import RunStore

    store = RunStore(fig_ctx.store_path)
    record = store.lookup(sim_hash) or store.record(sim_hash)
    if record is None or not record.meta_path.is_file():
        return ""
    try:
        meta = json.loads(record.meta_path.read_text(encoding="utf-8"))
        return str(meta.get("analysis") or "")
    except (OSError, json.JSONDecodeError):
        return ""


def _render_default_figure(
    assets: Path,
    check: Check,
    df: pd.DataFrame,
    fig_ctx: FigureContext,
) -> dict[str, Any] | None:
    """Render a default worst-case waveform PNG (or multi-condition summary) when no custom figure exists."""
    if df.empty or "value" not in df.columns:
        return None
    plt = _pyplot()
    if plt is None:
        return None

    row = _worst_row(df, check)
    marks = _parse_marks(row.get("marks"))
    cond_text = _condition_caption(row)

    waves: dict[str, Wave] | None = None
    analysis = ""
    sims = fig_ctx.sims_for(row)
    if sims and fig_ctx.store_path is not None:
        try:
            waves = fig_ctx.waves_for(row, 0)
            analysis = _sim_analysis_name(fig_ctx, sims[0])
        except Exception:
            waves = None

    fig = None
    slug = "waveform"
    caption = f"Worst-case waveform ({cond_text})" if cond_text else "Worst-case waveform"

    if waves:
        multi = {name: w for name, w in waves.items() if len(w.x) > 1}
        if multi:
            title = f"{check.id}: {check.text}"
            if cond_text:
                title = f"{title} ({cond_text})"
            fig = plot_waves(multi, marks=marks, title=title, analysis=analysis)

    if fig is None and len(df) >= 2:
        slug = "summary"
        caption = "Distribution across conditions" if check.mc is None else "Monte Carlo distribution"
        if check.mc is not None:
            caption += f" ({_condition_caption(row.drop(labels=['cond.mc'], errors='ignore'))})"
        fig = _plot_scalar_summary(df, check)

    if fig is None:
        return None

    assets.mkdir(parents=True, exist_ok=True)
    filename = f"{check.id}_{slug}.png"
    path = assets / filename
    try:
        fig.savefig(path, dpi=120, bbox_inches="tight")
    finally:
        plt.close(fig)
    return {
        "kind": "figure",
        "check": check.id,
        "caption": caption,
        "path": f"assets/{filename}",
    }


def _select_plot_waves(
    waves: dict[str, Wave],
    marks: list[dict[str, Any]],
    *,
    is_freq: bool,
    max_waves: int = 4,
) -> dict[str, Wave]:
    if len(waves) <= 1:
        return dict(waves)
    marked_names = [str(m.get("on")) for m in marks if m.get("on") and str(m.get("on")) in waves]
    if is_freq and marked_names:
        picked = {name: waves[name] for name in dict.fromkeys(marked_names)}
        return picked
    if is_freq:
        # Prefer signals that actually vary (skip flat 1 V / 0 V AC stimulus references).
        varying = {name: w for name, w in waves.items() if float(np.ptp(w.y)) > 1e-12}
        if varying:
            return dict(list(varying.items())[:max_waves])
    return dict(list(waves.items())[:max_waves])


def plot_waves(
    waves: dict[str, Wave],
    *,
    marks: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    title: str = "",
    analysis: str = "",
) -> Any:
    """Create a matplotlib Figure for a dict of multi-point ``Wave`` objects and optional marks.

    Automatically chooses a 2-panel Bode plot (magnitude dB + phase deg) for AC
    waves with phase, a log-log spectrum plot for noise, or a linear x-y plot
    for transient / DC sweeps.
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    multi = {name: w for name, w in waves.items() if len(w.x) > 1}
    if not multi:
        return None

    sample = next(iter(multi.values()))
    is_freq = _log_spaced(sample.x) or sample.phase is not None or analysis in ("ac", "stb", "noise") or analysis.startswith("ac_")
    is_noise = analysis == "noise" or any("noise" in name.lower() or "spectrum" in name.lower() for name in multi)

    selected = _select_plot_waves(multi, list(marks), is_freq=is_freq)
    if not selected:
        return None

    if is_noise:
        fig, ax = plt.subplots(figsize=(6.4, 3.6))
        for name, wave in selected.items():
            ax.loglog(wave.x, np.maximum(np.abs(wave.y), 1e-30), linewidth=1.6, label=name)
        _overlay_marks(ax, marks, is_db=False)
        ax.set_xlabel("Frequency (Hz)")
        ax.set_ylabel("Noise density (V/sqrt(Hz))")
        ax.grid(True, which="both", alpha=0.25)
        if title:
            ax.set_title(title, fontsize=10)
        ax.legend(loc="best", fontsize=8)
        fig.tight_layout()
        return fig

    if is_freq:
        has_phase = any(w.phase is not None for w in selected.values())
        if has_phase:
            fig, (ax_mag, ax_ph) = plt.subplots(2, 1, sharex=True, figsize=(6.4, 4.6))
            for name, wave in selected.items():
                mag_db = wave.db20().y
                ax_mag.semilogx(wave.x, mag_db, linewidth=1.6, label=name)
                if wave.phase is not None:
                    ax_ph.semilogx(wave.x, wave.phase_deg().y, linewidth=1.6, label=name)
            _overlay_marks(ax_mag, marks, is_db=True)
            _overlay_marks(ax_ph, marks, is_db=True, x_only=True)
            ax_mag.set_ylabel("Magnitude (dB)")
            ax_mag.grid(True, which="both", alpha=0.25)
            ax_ph.set_xlabel("Frequency (Hz)")
            ax_ph.set_ylabel("Phase (deg)")
            ax_ph.grid(True, which="both", alpha=0.25)
            if title:
                ax_mag.set_title(title, fontsize=10)
            ax_mag.legend(loc="best", fontsize=8)
            fig.tight_layout()
            return fig

        fig, ax = plt.subplots(figsize=(6.4, 3.6))
        for name, wave in selected.items():
            ax.semilogx(wave.x, wave.db20().y, linewidth=1.6, label=name)
        _overlay_marks(ax, marks, is_db=True)
        ax.set_xlabel("Frequency (Hz)")
        ax.set_ylabel("Magnitude (dB)")
        ax.grid(True, which="both", alpha=0.25)
        if title:
            ax.set_title(title, fontsize=10)
        ax.legend(loc="best", fontsize=8)
        fig.tight_layout()
        return fig

    # Linear time-domain or DC sweep.
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    for name, wave in selected.items():
        ax.plot(wave.x, wave.y, linewidth=1.6, label=name)
    _overlay_marks(ax, marks, is_db=False)
    is_tran = analysis == "tran" or analysis.startswith("tran_")
    ax.set_xlabel("Time (s)" if is_tran else "Sweep")
    ax.set_ylabel("Value")
    ax.grid(True, alpha=0.25)
    if title:
        ax.set_title(title, fontsize=10)
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    return fig


def _overlay_marks(
    ax: Any,
    marks: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    *,
    is_db: bool,
    x_only: bool = False,
) -> None:
    for mark in marks:
        kind = str(mark.get("kind") or "")
        label = str(mark.get("label") or "")
        x0 = mark.get("x0")
        x1 = mark.get("x1")
        y = mark.get("y")
        if kind == "vline" and x0 is not None:
            ax.axvline(float(x0), color="tab:red", linestyle="--", linewidth=1.1, label=None if x_only else label)
        elif kind == "span" and x0 is not None and x1 is not None:
            ax.axvspan(float(x0), float(x1), color="tab:green", alpha=0.18, label=None if x_only else label)
        elif not x_only and kind == "hline" and y is not None and not is_db:
            ax.axhline(float(y), color="tab:red", linestyle="--", linewidth=1.1, label=label)
        elif not x_only and kind == "point" and x0 is not None and y is not None and not is_db:
            ax.plot([float(x0)], [float(y)], "o", color="tab:red", markersize=5, label=label)


def _plot_scalar_summary(df: pd.DataFrame, check: Check) -> Any:
    import matplotlib.pyplot as plt

    values = np.asarray(df["value"], dtype=float)
    unit = str(getattr(check.measure, "unit", "") or "")
    fig, ax = plt.subplots(figsize=(6.4, 3.4))

    if check.mc is not None and len(values) >= 5:
        ax.hist(values, bins=min(25, max(8, len(values) // 4)), alpha=0.75, edgecolor="black")
        mean = float(np.mean(values))
        std = float(np.std(values, ddof=1))
        ax.axvline(mean, color="tab:blue", linestyle="--", label=f"mean = {format_display(mean, unit)}")
        ax.set_xlabel(f"{check.id} ({unit})" if unit else check.id)
        ax.set_ylabel("Count")
        ax.set_title(f"{check.id}: {check.text} (n={len(values)}, std={format_display(std, unit)})", fontsize=10)
    else:
        labels = [_condition_caption(df.iloc[i]) or f"#{i + 1}" for i in range(len(df))]
        x = np.arange(len(values))
        ax.bar(x, values, alpha=0.8)
        ax.set_xticks(x)
        ax.set_xticklabels(labels, rotation=25, ha="right", fontsize=8)
        ax.set_ylabel(unit or "Value")
        ax.set_title(f"{check.id}: {check.text}", fontsize=10)

    if check.limit is not None:
        if check.limit.op == "in_range" and check.limit.high is not None:
            ax.axhline(float(check.limit.value), color="tab:red", linestyle="--", linewidth=1.0, label=f"Limit {check.limit.display()}")
            ax.axhline(float(check.limit.high), color="tab:red", linestyle="--", linewidth=1.0)
        elif check.limit.value is not None and check.mc is None:
            ax.axhline(float(check.limit.value), color="tab:red", linestyle="--", linewidth=1.0, label=f"Limit {check.limit.display()}")
    ax.grid(True, axis="y", alpha=0.25)
    if ax.get_legend_handles_labels()[0]:
        ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    return fig
