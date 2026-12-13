"""High-level Python API facade for programmatic verification and optimization loops."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from averif.explore import SimResult, simulate
from averif.labels import apply_run_labels
from averif.planner import LoadedProject, Plan
from averif.report import load_scorecard
from averif.runner import Engine, new_invocation
from averif.sweep import run_sweep


@dataclass
class RunResult:
    """Outcome of :func:`run` or :func:`sweep`."""

    invocation: Path
    exit_code: int
    verdict: str
    scorecard: dict[str, Any]


def plan(
    design: str | None = None,
    *,
    root: Path | str | None = None,
    only: list[str] | None = None,
    tags: list[str] | None = None,
    profile: str | None = None,
    corner: str | None = None,
    sets: dict[str, Any] | None = None,
) -> Plan:
    """Build a verification :class:`Plan` without executing simulations."""
    loaded = LoadedProject(Path(root or Path.cwd()).resolve())
    return loaded.plan(
        design,
        only=only,
        tags=tags,
        profile=profile,
        corner=corner,
        sets=sets,
    )


def run(
    design: str | None = None,
    *,
    root: Path | str | None = None,
    only: list[str] | None = None,
    tags: list[str] | None = None,
    profile: str | None = None,
    corner: str | None = None,
    sets: dict[str, Any] | None = None,
    simulator: str | None = None,
    as_label: str | None = None,
    force: bool = False,
) -> RunResult:
    """Execute planned checks into a new invocation and return its scorecard."""
    loaded = LoadedProject(Path(root or Path.cwd()).resolve())
    built = loaded.plan(
        design,
        only=only,
        tags=tags,
        profile=profile,
        corner=corner,
        sets=sets,
    )
    _name, directory = new_invocation(loaded.config.store_path, built.design.name, "run")
    engine_name = simulator or loaded.config.simulator_default
    engine = Engine(built, directory, simulate=True, engine_name=engine_name)
    code = engine.execute()
    apply_run_labels(loaded.config.store_path, directory, as_label=as_label, force=force)
    scorecard = load_scorecard(directory) if (directory / "scorecard.yaml").is_file() else {}
    verdict = str(scorecard.get("verdict") or "")
    return RunResult(
        invocation=directory,
        exit_code=code,
        verdict=verdict,
        scorecard=scorecard,
    )


def sweep(
    design: str | None = None,
    *,
    varies: list[str],
    root: Path | str | None = None,
    only: list[str] | None = None,
    tags: list[str] | None = None,
    profile: str | None = None,
    corner: str | None = None,
    sets: dict[str, Any] | None = None,
    simulator: str | None = None,
    as_label: str | None = None,
    force: bool = False,
) -> RunResult:
    """Execute a parameter sweep into one invocation and return its scorecard."""
    loaded = LoadedProject(Path(root or Path.cwd()).resolve())
    directory, code = run_sweep(
        loaded,
        design,
        varies=list(varies),
        only=only,
        tags=tags,
        profile=profile,
        corner=corner,
        sets=sets,
        sim=simulator or loaded.config.simulator_default,
        as_label=as_label,
        force=force,
    )
    scorecard = load_scorecard(directory) if (directory / "scorecard.yaml").is_file() else {}
    verdict = str(scorecard.get("verdict") or "")
    return RunResult(
        invocation=directory,
        exit_code=code,
        verdict=verdict,
        scorecard=scorecard,
    )


__all__ = [
    "RunResult",
    "SimResult",
    "plan",
    "run",
    "simulate",
    "sweep",
]
