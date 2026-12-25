"""Condition expansion, trace-mode planning, and plan.md / plan.json."""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import itertools
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from averif.config import NOMINAL_CORNER, ProjectConfig, load_project_config
from averif.design import Design, load_design
from averif.errors import PlanError
from averif.measure import Context, TraceRecord
from averif.render import referenced_tokens
from averif.spec import Check, Spec
from averif.units import format_compact, parse_number, parse_value, units_compatible


def maybe_number(value: Any) -> Any:
    """Parse spice numbers and leave role names and other strings alone."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return parse_value(value)
        except ValueError:
            return value
    return value


@dataclass
class Condition:
    """One point in a check's evaluation space."""

    corner: str
    mc: int | None
    params: dict[str, float]
    args: dict[str, Any]
    axes: dict[str, Any]
    # From MonteCarlo.variations when ``mc`` is set; None for non-MC conditions.
    mc_variations: str | None = None
    # MonteCarlo.seed when the user set one; None for non-MC conditions.
    mc_seed: int | None = None
    # Chunked MC window (Spectre runs numruns=mc_chunk_count firstrun=mc_chunk_start).
    mc_chunk_start: int | None = None
    mc_chunk_count: int = 1

    def key(self, fn: Callable, static_args: dict[str, Any] | None = None) -> tuple:
        static = static_args or {}
        arg_items = tuple(sorted((key, repr(val)) for key, val in {**static, **self.args}.items()))
        param_items = tuple(sorted((key, repr(float(val))) for key, val in self.params.items()))
        return (
            fn.__module__,
            fn.__name__,
            self.corner,
            self.mc,
            self.mc_variations,
            self.mc_seed,
            arg_items,
            param_items,
        )

    def structure_key(self, static_args: dict[str, Any] | None = None) -> tuple:
        """Identity that ignores Monte Carlo sample index (same DAG shape)."""
        static = static_args or {}
        arg_items = tuple(sorted((key, repr(val)) for key, val in {**static, **self.args}.items()))
        axes = {key: value for key, value in self.axes.items() if key != "mc"}
        axis_items = tuple(sorted((key, repr(value)) for key, value in axes.items()))
        return (self.corner, arg_items, axis_items)


@dataclass
class Plan:
    project: ProjectConfig
    design: Design
    spec: Spec
    checks: list[Check]
    conditions: dict[str, list[Condition]]
    traces: dict[str, list[tuple[Condition, TraceRecord]]] = field(default_factory=dict)
    filter: dict[str, Any] = field(default_factory=dict)
    parameter_overrides: dict[str, float] = field(default_factory=dict)

    @property
    def effective_parameters(self) -> dict[str, float]:
        """Design defaults with ``--set`` / sweep overrides applied."""
        params = dict(self.design.parameters)
        params.update(self.parameter_overrides)
        return params

    @property
    def check_ids(self) -> list[str]:
        return [check.id for check in self.checks]

    def simulator_for(self, check_id: str) -> str:
        routed: list[str] = []
        for _cond, record in self.traces.get(check_id, []):
            for sim in record.sims:
                routed.append(sim.routed_simulator)
        if "spectre" in routed:
            return "spectre"
        if "vacask" in routed:
            return "vacask"
        if routed:
            return routed[0]
        return self.project.simulator_default


class LoadedProject:
    """A project directory ready to plan."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.config = load_project_config(self.root)
        self.spec_module = load_spec_module(self.root)
        if not hasattr(self.spec_module, "spec"):
            raise PlanError(f"{self.root / 'spec.py'} does not define spec")
        self.spec = self.spec_module.spec
        if not isinstance(self.spec, Spec):
            raise PlanError(f"{self.root / 'spec.py'}: spec is not an averif.Spec")

    def plan(
        self,
        design_name: str | None,
        *,
        only: list[str] | None = None,
        tags: list[str] | None = None,
        profile: str | None = None,
        corner: str | None = None,
        sets: dict[str, Any] | None = None,
    ) -> Plan:
        design = load_design(self.root, design_name)
        return build_plan(
            self.config,
            design,
            self.spec,
            only=only,
            tags=tags,
            profile=profile,
            corner=corner,
            sets=sets,
        )


def load_spec_module(root: Path):
    """Execute a project's spec.py with that directory scoped on sys.path."""
    root = Path(root).resolve()
    spec_path = root / "spec.py"
    if not spec_path.is_file():
        raise PlanError(f"missing {spec_path}")
    digest = hashlib.sha256(str(root).encode()).hexdigest()[:12]
    root_text = str(root)
    added_path = root_text not in sys.path
    had_measures = "measures" in sys.modules
    prev_measures = sys.modules.get("measures")
    if added_path:
        sys.path.insert(0, root_text)
    try:
        measures_path = root / "measures.py"
        if measures_path.is_file():
            measures = _load_module(measures_path, f"averif_user_{digest}_measures")
            sys.modules["measures"] = measures
        else:
            sys.modules.pop("measures", None)
        return _load_module(spec_path, f"averif_user_{digest}_spec")
    finally:
        if added_path and root_text in sys.path:
            sys.path.remove(root_text)
        if had_measures:
            sys.modules["measures"] = prev_measures  # type: ignore[assignment]
        else:
            sys.modules.pop("measures", None)


def _load_module(path: Path, name: str):
    module_spec = importlib.util.spec_from_file_location(name, path)
    if module_spec is None or module_spec.loader is None:
        raise PlanError(f"cannot import {path}")
    module = importlib.util.module_from_spec(module_spec)
    sys.modules[name] = module
    module_spec.loader.exec_module(module)
    return module


def build_plan(
    project: ProjectConfig,
    design: Design,
    spec: Spec,
    *,
    only: list[str] | None = None,
    tags: list[str] | None = None,
    profile: str | None = None,
    corner: str | None = None,
    sets: dict[str, Any] | None = None,
) -> Plan:
    """Validate the spec, expand conditions, and trace every measure."""
    from averif.filters import select_checks

    overrides = _parse_sets(design, sets or {})
    selected, filter_info = select_checks(
        list(spec.checks),
        only=only,
        tags=tags,
        profile=profile,
    )

    if corner is not None:
        _require_known_corner(project, corner)

    conditions: dict[str, list[Condition]] = {}
    traces: dict[str, list[tuple[Condition, TraceRecord]]] = {}
    for check in selected:
        _validate_check(project, design, check)
        # Checks that do not pin corners follow [corners].default. --corner
        # then selects that one corner instead of filtering the default away.
        expanded = expand_conditions(
            project,
            design,
            check,
            overrides,
            corner_override=corner if check.corners is None else None,
        )
        if corner is not None:
            expanded = [item for item in expanded if item.corner == corner]
        if not expanded:
            raise PlanError(f"check {check.id} has no conditions after filtering")
        conditions[check.id] = expanded
        traced_by_structure: dict[tuple, TraceRecord] = {}
        traced: list[tuple[Condition, TraceRecord]] = []
        for item in expanded:
            structure = item.structure_key(check.args)
            if structure not in traced_by_structure:
                _cond, record = _trace_one(project, design, check, item)
                traced_by_structure[structure] = record
            traced.append((item, traced_by_structure[structure]))
        traces[check.id] = traced
        # Bisection checks vary parameters per trial; never chunk across draws.
        if any(sim.search for _c, rec in traced for sim in rec.sims):
            for item in expanded:
                if item.mc is not None:
                    item.mc_chunk_start = item.mc
                    item.mc_chunk_count = 1
        _check_corner_files(project, design, check, expanded, traces[check.id])
        _check_deck_tokens(design, check, traces[check.id])

    if overrides:
        filter_info = dict(filter_info)
        filter_info["set"] = {key: float(value) for key, value in sorted(overrides.items())}

    return Plan(
        project=project,
        design=design,
        spec=spec,
        checks=selected,
        conditions=conditions,
        traces=traces,
        filter=filter_info,
        parameter_overrides=dict(overrides),
    )


def _parse_sets(design: Design, sets: dict[str, Any]) -> dict[str, float]:
    parsed: dict[str, float] = {}
    for key, value in sets.items():
        if key not in design.parameters:
            raise PlanError(
                f"unknown parameter {key!r}; add it under [parameters] in design.toml"
            )
        try:
            parsed[key] = parse_number(value)
        except ValueError as exc:
            raise PlanError(f"--set {key}: {exc}") from exc
    return parsed


def _validate_check(project: ProjectConfig, design: Design, check: Check) -> None:
    measure = check.measure
    unit = getattr(measure, "unit", None)
    if unit is None:
        raise PlanError(f"check {check.id}: {measure.__name__} is not decorated with @measure")
    if check.limit is not None and not units_compatible(unit, check.limit.unit):
        raise PlanError(
            f"check {check.id}: limit unit {check.limit.unit!r} is incompatible with "
            f"{measure.__name__} unit {unit!r}"
        )
    for name in check.args:
        _classify(name, measure, design, check.id)
    for name in list(check.over) + list(check.fixed):
        _classify(name, measure, design, check.id)
    for point in check.points:
        for name in point:
            _classify(name, measure, design, check.id)
    corners = check.corners if check.corners is not None else project.corners_default
    known = (
        set(project.corner_files)
        | set(project.ngspice_corner_files)
        | set(project.vacask_corner_files)
    )
    for name in corners:
        if name in known:
            continue
        if name == NOMINAL_CORNER and not known:
            continue
        raise PlanError(f"check {check.id}: unknown corner {name!r}")


def _classify(name: str, measure: Callable, design: Design, check_id: str) -> str:
    if name in _arg_names(measure):
        return "arg"
    if name in design.parameters:
        return "param"
    raise PlanError(f"check {check_id}: unknown name {name!r} for {measure.__name__}")


def _arg_names(measure: Callable) -> set[str]:
    names = set()
    for key, param in inspect.signature(measure).parameters.items():
        if key == "ctx":
            continue
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        names.add(key)
    return names


def _require_known_corner(project: ProjectConfig, corner: str) -> None:
    known = (
        set(project.corner_files)
        | set(project.ngspice_corner_files)
        | set(project.vacask_corner_files)
    )
    if corner in known or (corner == NOMINAL_CORNER and not known):
        return
    known_text = ", ".join(sorted(known)) or NOMINAL_CORNER
    raise PlanError(f"unknown corner {corner!r}; known: {known_text}")


def expand_conditions(
    project: ProjectConfig,
    design: Design,
    check: Check,
    overrides: dict[str, float],
    corner_override: str | None = None,
) -> list[Condition]:
    if check.corners is not None:
        corners = list(check.corners)
    elif corner_override is not None:
        corners = [corner_override]
    else:
        corners = list(project.corners_default)
    fixed_args, fixed_params = _split_mapping(check.fixed, check.measure, design)
    axes = []
    for name, values in check.over.items():
        kind = _classify(name, check.measure, design, check.id)
        axes.append((name, kind, [maybe_number(value) for value in values]))
    points = list(_cartesian(axes))
    for point in check.points:
        kinded = {}
        for name, value in point.items():
            kinded[name] = (_classify(name, check.measure, design, check.id), maybe_number(value))
        points.append(kinded)
    if not points:
        points = [{}]

    samples = range(1, check.mc.samples + 1) if check.mc is not None else (None,)
    mc_variations = check.mc.variations if check.mc is not None else None
    mc_seed = check.mc.seed if check.mc is not None else None
    mc_total = check.mc.samples if check.mc is not None else None
    mc_chunk = max(1, int(check.mc.chunk)) if check.mc is not None else 1
    expanded: list[Condition] = []
    for corner, mc, point in itertools.product(corners, samples, points):
        params = dict(design.parameters)
        params.update(overrides)
        params.update(fixed_params)
        args = dict(fixed_args)
        axis_values: dict[str, Any] = {}
        for name, (kind, value) in point.items():
            axis_values[name] = value
            if kind == "param":
                params[name] = float(value)
            else:
                args[name] = value
        for name, value in overrides.items():
            axis_values.setdefault(name, value)
        for name, value in fixed_params.items():
            axis_values.setdefault(name, value)
        for name, value in fixed_args.items():
            axis_values.setdefault(name, value)
        chunk_start: int | None = None
        chunk_count = 1
        if mc is not None:
            axis_values["mc"] = mc
            assert mc_total is not None
            chunk_start = ((mc - 1) // mc_chunk) * mc_chunk + 1
            chunk_end = min(chunk_start + mc_chunk - 1, mc_total)
            chunk_count = chunk_end - chunk_start + 1
        expanded.append(
            Condition(
                corner=corner,
                mc=mc,
                params=params,
                args=args,
                axes=axis_values,
                mc_variations=mc_variations if mc is not None else None,
                mc_seed=mc_seed if mc is not None else None,
                mc_chunk_start=chunk_start,
                mc_chunk_count=chunk_count,
            )
        )
    return expanded


def _split_mapping(mapping: dict, measure: Callable, design: Design) -> tuple[dict, dict]:
    args: dict[str, Any] = {}
    params: dict[str, float] = {}
    for name, value in mapping.items():
        parsed = maybe_number(value)
        if name in _arg_names(measure):
            args[name] = parsed
        else:
            params[name] = float(parsed)
    return args, params


def _cartesian(axes: list[tuple[str, str, list]]) -> list[dict]:
    if not axes:
        return []
    names = [axis[0] for axis in axes]
    kinds = [axis[1] for axis in axes]
    values = [axis[2] for axis in axes]
    points = []
    for combo in itertools.product(*values):
        point = {}
        for name, kind, value in zip(names, kinds, combo):
            point[name] = (kind, value)
        points.append(point)
    return points


def route_simulator(
    project: ProjectConfig, design: Design, analysis: str, tb: str | None = None
) -> str:
    """`.scs` runs on spectre, `.sim` runs on vacask, `.cir` uses the project default."""
    _key, path = design.testbench_for(analysis, tb=tb)
    suffixes = [path.suffix.lower()]
    template = design.analysis_template(analysis, tb=tb)
    if template is not None:
        suffixes.append(template.suffix.lower())
    if ".scs" in suffixes:
        return "spectre"
    if ".sim" in suffixes:
        return "vacask"
    return project.simulator_default


def _trace_one(project: ProjectConfig, design: Design, check: Check, cond: Condition) -> tuple[Condition, TraceRecord]:
    record = TraceRecord()

    def routed(analysis: str, tb: str | None = None) -> str:
        return route_simulator(project, design, analysis, tb=tb)

    ctx = Context(
        mode="trace",
        params=cond.params,
        settings=design.settings,
        corner=cond.corner,
        mc=cond.mc,
        design=design,
        project=project,
        routed_for=routed,
        trace=record,
    )
    kwargs = call_kwargs(check.measure, check.args, cond.args, check.id)
    try:
        check.measure(ctx, **kwargs)
    except PlanError:
        raise
    except KeyError as exc:
        raise PlanError(f"check {check.id}: {exc}") from exc
    except Exception as exc:
        raise PlanError(f"check {check.id}: trace failed: {exc}") from exc
    return cond, record


def call_kwargs(measure: Callable, static: dict, cond_args: dict, check_id: str) -> dict[str, Any]:
    names = _arg_names(measure)
    merged: dict[str, Any] = {}
    for key, value in {**static, **cond_args}.items():
        if key not in names:
            raise PlanError(f"check {check_id}: {measure.__name__} has no argument {key!r}")
        merged[key] = value
    return merged


def _check_corner_files(project, design, check, conditions, traced) -> None:
    for cond, record in traced:
        simulators = {sim.routed_simulator for sim in record.sims} or {project.simulator_default}
        for simulator in simulators:
            path = project.corner_file(cond.corner, simulator)
            if path is None:
                continue
            if not path.is_file():
                raise PlanError(f"check {check.id}: missing corner file {path}")


def _check_deck_tokens(design: Design, check: Check, traced) -> None:
    known = set(design.parameters) | set(design.roles)
    files: list[Path] = [design.netlist]
    seen: set[Path] = set()
    for _cond, record in traced:
        for sim in record.sims:
            files.append(Path(sim.testbench))
            template = design.analysis_template(sim.analysis, tb=sim.testbench_key)
            if template is not None:
                files.append(template)
    for path in files:
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        for token in referenced_tokens(path.read_text(encoding="utf-8")):
            if token not in known:
                raise PlanError(f"check {check.id}: unresolved {{{token}}} in {path.name}")


def dependency_condition(design: Design, parent: Condition, measure_fn: Callable, overrides: dict) -> Condition:
    """Condition a ctx.need() resolves against: same corner and parameters, plus overrides."""
    params = dict(parent.params)
    args: dict[str, Any] = {}
    corner = parent.corner
    mc = parent.mc
    axes = dict(parent.axes)
    for key, value in overrides.items():
        parsed = maybe_number(value)
        if key == "corner":
            corner = str(parsed)
            continue
        if key == "mc":
            mc = None if parsed is None else int(parsed)
            continue
        if key in _arg_names(measure_fn):
            args[key] = parsed
            axes[key] = parsed
        elif key in design.parameters:
            params[key] = float(parsed)
            axes[key] = float(parsed)
        else:
            raise PlanError(f"need {measure_fn.__name__}: unknown override {key!r}")
    # Caller-only sweep args (for example overdrive) do not apply to the dependency.
    axes = {key: value for key, value in axes.items() if key in args or key in params or key == "mc"}
    if mc is None:
        axes.pop("mc", None)
    else:
        axes["mc"] = mc
    same_mc = mc is not None and mc == parent.mc
    return Condition(
        corner=corner,
        mc=mc,
        params=params,
        args=args,
        axes=axes,
        mc_variations=parent.mc_variations if mc is not None else None,
        mc_seed=parent.mc_seed if mc is not None else None,
        mc_chunk_start=parent.mc_chunk_start if same_mc else mc,
        mc_chunk_count=parent.mc_chunk_count if same_mc else 1,
    )


def write_plan_files(
    plan: Plan,
    directory: Path,
    invocation: str,
    *,
    git_commit: str = "",
    git_dirty: bool = True,
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    payload = plan_document(plan, invocation, git_commit=git_commit, git_dirty=git_dirty)
    (directory / "plan.json").write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    (directory / "plan.md").write_text(render_plan_md(plan, invocation, git_commit, git_dirty), encoding="utf-8")


def plan_document(plan: Plan, invocation: str, *, git_commit: str, git_dirty: bool) -> dict:
    checks = []
    for check in plan.checks:
        conds = plan.conditions[check.id]
        sims = []
        for _cond, record in plan.traces[check.id]:
            for sim in record.sims:
                sims.append(
                    {
                        "analysis": sim.analysis,
                        "testbench": sim.testbench_key,
                        "simulator": sim.routed_simulator,
                        "search": sim.search,
                    }
                )
        checks.append(
            {
                "id": check.id,
                "measure": check.measure_name,
                "simulator": plan.simulator_for(check.id),
                "points": len(conds),
                "corners": sorted({cond.corner for cond in conds}),
                "sims": _unique_sims(sims),
            }
        )
    payload: dict[str, Any] = {
        "invocation": invocation,
        "project": plan.project.name,
        "design": plan.design.name,
        "simulator_default": plan.project.simulator_default,
        "git_commit": git_commit,
        "git_dirty": git_dirty,
        "checks": [check.id for check in plan.checks],
        "check_details": checks,
        "shared_needs": shared_needs(plan),
        "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if plan.filter:
        payload["filter"] = dict(plan.filter)
    return payload


def _unique_sims(sims: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for sim in sims:
        key = (sim["analysis"], sim["testbench"], sim["simulator"], sim["search"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(sim)
    return unique


def shared_needs(plan: Plan) -> list[dict]:
    grouped: dict[tuple, set[str]] = {}
    counts: dict[tuple, int] = {}
    for check in plan.checks:
        for cond, record in plan.traces[check.id]:
            for measure_fn, _overrides in record.needs:
                key = (measure_fn.__name__, cond.corner, cond.mc)
                grouped.setdefault(key, set()).add(check.id)
                counts[key] = counts.get(key, 0) + 1
    rows = []
    for (name, corner, mc), consumers in grouped.items():
        rows.append(
            {
                "measure": name,
                "corner": corner,
                "mc": mc,
                "points": counts[(name, corner, mc)],
                "consumers": sorted(consumers),
            }
        )
    rows.sort(key=lambda item: (item["measure"], item["corner"] or "", item["mc"] or 0))
    return rows


def render_plan_md(plan: Plan, invocation: str, git_commit: str, git_dirty: bool) -> str:
    git = git_commit or "unknown"
    dirty = "dirty" if git_dirty else "clean"
    lines = [
        f"# Verification Plan: {plan.design.name}",
        "",
        f"- **Invocation:** `{invocation}`",
        f"- **Design:** `{plan.design.name}` (`{plan.design.netlist.name}`)",
        f"- **Default simulator:** `{plan.project.simulator_default}`",
        f"- **Git:** `{git}` ({dirty})",
        "",
        "## Checks & Expansion",
        "",
        "| Check | Measure | Testbench / Analysis | Simulator | Corners | Sweep / MC | Points |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | ---: |",
    ]
    for check in plan.checks:
        conds = plan.conditions[check.id]
        sims = []
        for _cond, record in plan.traces[check.id]:
            sims.extend(record.sims)
        if sims:
            first = sims[0]
            bench = f"`{first.testbench_key}` / `{first.analysis}`"
            if first.search:
                bench += " (bisection)"
        else:
            bench = "—"
        corners = ", ".join(sorted({cond.corner for cond in conds}))
        sweep = _sweep_text(check, conds)
        lines.append(
            f"| **{check.id}** | `{check.measure_name}` | {bench} | `{plan.simulator_for(check.id)}` | "
            f"`{corners}` | {sweep} | {len(conds)} |"
        )
    held = held_fixed_lines(plan)
    if held:
        lines.extend(
            [
                "",
                "## Axes not in this plan",
                "",
                "These parameters stay at one value here. Other checks in `spec.py` sweep them.",
                "",
                *held,
            ]
        )
    needs = shared_needs(plan)
    if needs:
        lines.extend(["", "## Resolved Dependency Nodes", ""])
        for item in needs:
            mc = f", mc={item['mc']}" if item["mc"] is not None else ""
            consumers = ", ".join(item["consumers"])
            lines.append(
                f"- `{item['measure']}(corner={item['corner']!r}{mc})` — "
                f"{item['points']} point(s), used by {consumers}"
            )
    lines.append("")
    return "\n".join(lines)


def held_fixed_lines(plan: Plan) -> list[str]:
    """Parameters this plan holds fixed while some other check sweeps them.

    Empty when every swept axis in ``spec.py`` is already on this plan, or when
    no other check has a multi-value ``over`` grid.
    """
    selected = {check.id for check in plan.checks}
    covered: dict[str, list[Any]] = {}
    tags: dict[str, list[str]] = {}
    for check in plan.spec.checks:
        if check.id in selected:
            continue
        for name, values in check.over.items():
            grid = list(values)
            if len(grid) < 2:
                continue
            bucket = covered.setdefault(str(name), [])
            for value in grid:
                if not any(_same_axis(value, existing) for existing in bucket):
                    bucket.append(value)
            tag_bucket = tags.setdefault(str(name), [])
            for tag in check.tags:
                if tag not in tag_bucket:
                    tag_bucket.append(tag)
    lines = []
    for name in sorted(covered):
        if not _plan_holds_one(plan, name):
            continue
        fixed = _fixed_text(plan, name)
        cover = ", ".join(_axis_text(value) for value in covered[name])
        tag_text = ""
        if tags.get(name):
            label = "tag" if len(tags[name]) == 1 else "tags"
            tag_text = f" ({label} {', '.join(tags[name])})"
        lines.append(f"- `{name}` fixed at {fixed}; other checks cover {cover}{tag_text}")
    return lines


def _plan_holds_one(plan: Plan, name: str) -> bool:
    """True when this plan does not put more than one value on ``name``."""
    seen: set[str] = set()
    for check in plan.checks:
        for cond in plan.conditions.get(check.id, []):
            if name in cond.axes:
                seen.add(repr(cond.axes[name]))
    return len(seen) <= 1


def _fixed_text(plan: Plan, name: str) -> str:
    if name in plan.effective_parameters:
        return _axis_text(plan.effective_parameters[name])
    for check in plan.checks:
        for cond in plan.conditions.get(check.id, []):
            if name in cond.params:
                return _axis_text(cond.params[name])
    return "the design default"


def _axis_text(value: Any) -> str:
    number = maybe_number(value)
    if isinstance(number, bool) or not isinstance(number, (int, float)):
        return str(value)
    number = float(number)
    if 1e-3 <= abs(number) < 1e3:
        return f"{number:.6g}"
    return format_compact(number)


def _same_axis(left: Any, right: Any) -> bool:
    a = maybe_number(left)
    b = maybe_number(right)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(float(a) - float(b)) <= 1e-12 * max(1.0, abs(float(a)), abs(float(b)))
    return a == b


def _sweep_text(check: Check, conds: list[Condition]) -> str:
    if check.mc is not None:
        return (
            f"{check.mc.samples} samples (`{check.mc.stat}`, "
            f"variations={check.mc.variations})"
        )
    parts = []
    for name, values in check.over.items():
        rendered = ", ".join(format_compact(maybe_number(value)) if _is_number(value) else str(value) for value in values)
        parts.append(f"`{name}` ∈ [{rendered}]")
    for name, value in check.fixed.items():
        shown = format_compact(maybe_number(value)) if _is_number(value) else str(value)
        parts.append(f"`{name}={shown}`")
    return ", ".join(parts) if parts else "—"


def _is_number(value: Any) -> bool:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return True
    if isinstance(value, str):
        try:
            parse_value(value)
            return True
        except ValueError:
            return False
    return False
