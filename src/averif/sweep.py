"""Design-parameter sweeps: explore sizing/bias under a check subset."""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any

from averif.checks import aggregate_checks, exit_code, verdict_of
from averif.design import Design, load_design
from averif.errors import PlanError
from averif.executor.scheduler import print_verdict_summary, run_scheduler
from averif.labels import apply_run_labels
from averif.planner import LoadedProject
from averif.runner import Engine, new_invocation
from averif.units import format_compact, parse_value


def parse_vary(text: str) -> tuple[str, list[float]]:
    """Parse ``name=start:stop:count`` or ``name=v1,v2,v3`` into values."""
    if "=" not in text:
        raise PlanError(f"--vary expects name=start:stop:n or name=v1,v2,…, got {text!r}")
    name, spec = text.split("=", 1)
    name = name.strip()
    if not name:
        raise PlanError(f"--vary missing parameter name in {text!r}")
    spec = spec.strip()
    if not spec:
        raise PlanError(f"--vary {name}: empty value list")
    if ":" in spec and "," not in spec:
        parts = [part.strip() for part in spec.split(":")]
        if len(parts) != 3:
            raise PlanError(f"--vary {name}: expected start:stop:count, got {spec!r}")
        start = parse_value(parts[0])
        stop = parse_value(parts[1])
        try:
            count = int(parts[2])
        except ValueError as exc:
            raise PlanError(f"--vary {name}: count must be an integer, got {parts[2]!r}") from exc
        if count < 2:
            raise PlanError(f"--vary {name}: count must be >= 2, got {count}")
        if count == 2:
            values = [start, stop]
        else:
            step = (stop - start) / (count - 1)
            values = [start + step * index for index in range(count)]
    else:
        values = [parse_value(part.strip()) for part in spec.split(",") if part.strip()]
        if not values:
            raise PlanError(f"--vary {name}: empty value list")
    return name, values


def expand_vary_grid(varies: list[str], design: Design) -> tuple[list[dict[str, float]], list[str]]:
    """Cartesian product of ``--vary`` axes; validate names against design parameters."""
    if not varies:
        raise PlanError("averif sweep requires at least one --vary")
    axes: list[tuple[str, list[float]]] = []
    labels: list[str] = []
    for item in varies:
        name, values = parse_vary(item)
        if name not in design.parameters:
            raise PlanError(
                f"unknown parameter {name!r}; add it under [parameters] in design.toml"
            )
        axes.append((name, values))
        labels.append(item.strip())
    names = [axis[0] for axis in axes]
    if len(set(names)) != len(names):
        raise PlanError("duplicate parameter in --vary")
    grid = []
    for combo in itertools.product(*[axis[1] for axis in axes]):
        grid.append({name: float(value) for name, value in zip(names, combo)})
    return grid, labels


def run_sweep(
    loaded: LoadedProject,
    design_name: str | None,
    *,
    varies: list[str],
    only: list[str] | None = None,
    tags: list[str] | None = None,
    profile: str | None = None,
    corner: str | None = None,
    sets: dict[str, Any] | None = None,
    sim: str = "fake",
    as_label: str | None = None,
    force: bool = False,
) -> tuple[Path, int]:
    """Execute a parameter sweep into one invocation; return ``(directory, exit_code)``."""
    design = load_design(loaded.root, design_name)
    grid, vary_labels = expand_vary_grid(varies, design)
    base_sets = dict(sets or {})

    base_plan = loaded.plan(
        design_name,
        only=only,
        tags=tags,
        profile=profile,
        corner=corner,
        sets=base_sets,
    )
    filter_info = dict(base_plan.filter)
    filter_info["vary"] = vary_labels
    base_plan.filter = filter_info

    _name, directory = new_invocation(loaded.config.store_path, design.name, "sweep")
    final = Engine(base_plan, directory, simulate=True, engine_name=sim, write_outputs=True)
    if hasattr(final.adapter, "preflight"):
        final.adapter.preflight()
    final.begin_invocation()

    all_rows: list[dict[str, Any]] = []
    sensitivity: list[dict[str, Any]] = []

    for point in grid:
        merged = dict(base_sets)
        merged.update(point)
        point_plan = loaded.plan(
            design_name,
            only=only,
            tags=tags,
            profile=profile,
            corner=corner,
            sets=merged,
        )
        point_engine = Engine(
            point_plan,
            directory,
            simulate=True,
            engine_name=sim,
            write_outputs=False,
            store=final.store,
            slots=final.slots,
            events=final.events,
            progress=final.progress,
            sim_executor=final.sim_executor,
        )
        point_engine._invocation_t0 = final._invocation_t0
        run_scheduler(point_engine, finalize=False)
        for row in point_engine.rows:
            annotated = dict(row)
            axes = dict(annotated.get("axes") or {})
            axes.update(point)
            annotated["axes"] = axes
            all_rows.append(annotated)
        point_summary = aggregate_checks(point_plan.checks, point_engine.rows)
        sensitivity.append(
            {
                "vary": {key: float(value) for key, value in point.items()},
                "checks": {
                    item["id"]: {
                        "status": item["status"],
                        "display_value": item.get("display_value") or "",
                        "value": item.get("value"),
                        "margin_pct": item.get("margin_pct"),
                    }
                    for item in point_summary
                },
            }
        )
        point_text = " ".join(f"{key}={format_compact(value)}" for key, value in point.items())
        print(f"sweep point {point_text}")

    if final.progress is not None and final.progress.phase != "interrupted":
        final.progress.set_phase("done")
    summarized = aggregate_checks(base_plan.checks, all_rows)
    verdict = verdict_of(base_plan.checks, summarized)
    final.rows = all_rows
    final.sensitivity = sensitivity
    final.write_outputs(summarized, verdict)
    print_verdict_summary(summarized, verdict, directory, sim)

    for label, inv_name in apply_run_labels(
        loaded.config.store_path, directory, as_label=as_label, force=force
    ):
        print(f"label {label} -> {inv_name}")
    return directory, exit_code(verdict)
