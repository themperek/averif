"""Render one analysis and return its waves or operating point.

Checks stay the normal path. This is the ad-hoc one: same deck rendering,
content-addressed cache, and waveform reader, without a measure or a scorecard.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from averif.config import NOMINAL_CORNER, ProjectConfig, load_project_config
from averif.design import Design, load_design
from averif.errors import AverifError, PlanError
from averif.executor.license import LicenseCheck
from averif.executor.sim_runner import SimExecutor
from averif.executor.slots import SlotPool
from averif.measure import DependencyNotReady, Wave
from averif.oppoint import OpPoint, format_device_table
from averif.sim import available_simulators, create_adapter
from averif.sim.base import SimRequest, wants_save_all
from averif.store.invocations import new_invocation
from averif.store.runs import RunStore
from averif.store.wave_links import wave_leaf
from averif.units import format_compact, format_display, parse_value


@dataclass
class SimResult:
    """One rendered simulation: waves, and the operating point when every wave is a sample."""

    design: str
    analysis: str
    corner: str
    simulator: str
    params: dict[str, float]
    overrides: dict[str, float]
    waves: dict[str, Wave]
    op: dict[str, float] | None
    work_dir: Path
    deck: Path
    log: Path
    sim_hash: str
    cached: bool
    mc: int | None = None
    oppoint: OpPoint | None = None


def simulate(
    analysis: str,
    *,
    root: Path | str | None = None,
    design: str | None = None,
    corner: str | None = None,
    params: dict[str, Any] | None = None,
    save: list[str] | tuple[str, ...] | None = None,
    simulator: str | None = None,
    mc: int | None = None,
) -> SimResult:
    """Render ``analysis`` at one corner and parameter point, run it, and return the waves.

    ``root`` is the project directory (default: the working directory). ``params``
    overrides ``[parameters]`` in ``design.toml`` (same names as ``averif sim
    --set``). ``save`` lists nets or ``role:`` names to keep. Pass nothing and
    the call uses ``[simulation] save`` from ``project.toml`` when that list
    exists; otherwise it keeps every node. Keeping every node is the slow path
    on a segmented bus. A repeat of the same deck is a cache hit.

    ``mc`` is one Monte Carlo sample index (Spectre ``numruns=1 firstrun=<mc>``),
    not a sample count. A campaign is ``averif run`` with ``MonteCarlo`` on the check.

    Example, a trim-code operating point::

        result = simulate("dcop", design="pixel_fe", corner="tt", params={"b0": 1.2})
        result.op["v(csa_out)"]

    Example, one transient edge with an explicit save list::

        result = simulate(
            "tran_strobe",
            design="latched_comparator",
            corner="tt",
            save=["role:clock", "role:output_p"],
        )
        result.waves["role:output_p"].crossing(0.6, edge="rising")
    """
    project_root = Path(root or Path.cwd()).resolve()
    config = load_project_config(project_root)
    loaded = load_design(project_root, design)
    engine = _engine_name(config, simulator)
    chosen = _corner_name(config, corner)
    merged, overrides = _merge_params(loaded, params or {})
    save_tokens = _save_tokens(config, save)
    resolved = _resolved_roles(loaded, save_tokens)
    _tb_key, tb_path = loaded.testbench_for(analysis)
    corner_file = config.corner_file(chosen, engine)
    if engine != "fake" and corner_file is not None and not corner_file.is_file():
        raise PlanError(f"missing corner file {corner_file}")

    request = SimRequest(
        analysis=analysis,
        testbench=tb_path,
        netlist=loaded.netlist,
        corner_file=corner_file,
        params=merged,
        save=save_tokens,
        resolved=resolved,
        corner=chosen,
        mc=mc,
        mc_variations="mismatch" if mc is not None else None,
        analysis_template=loaded.analysis_template(analysis),
        temperature=merged.get("temperature"),
    )
    adapter = create_adapter(engine, config, store_root=config.store_path)
    try:
        adapter.check_supported(request)
    except PlanError:
        raise
    except RuntimeError as exc:
        raise PlanError(str(exc)) from exc

    store = RunStore(config.store_path)
    slots = SlotPool(config.slots_dir, config.max_jobs)
    executor = SimExecutor(
        adapter=adapter, store=store, slots=slots,
        license_check=LicenseCheck.for_simulator(config, adapter.name),
    )
    leaf = wave_leaf(analysis=analysis, corner=chosen, mc=mc, extras=overrides)

    def _lazy_wave_dir() -> Path:
        _name, directory = new_invocation(config.store_path, loaded.name, "sim")
        return directory / "waves"

    try:
        execution = executor.execute(
            request,
            deck_dir=loaded.root,
            wave_dir=_lazy_wave_dir,
            check_id="_explore",
            leaf=leaf,
        )
    except PlanError:
        raise
    except DependencyNotReady as exc:
        raise AverifError(exc.reason) from exc

    return SimResult(
        design=loaded.name,
        analysis=analysis,
        corner=chosen,
        simulator=engine,
        params=merged,
        overrides=overrides,
        waves=execution.waves,
        op=_operating_point(execution.waves),
        work_dir=execution.work_dir,
        deck=execution.deck,
        log=execution.work_dir / "sim.log",
        sim_hash=execution.sim_hash,
        cached=execution.cached,
        mc=mc,
        oppoint=execution.oppoint,
    )


def format_report(
    result: SimResult,
    *,
    root: Path | str | None = None,
    show_devices: bool = False,
) -> str:
    """Text table: operating point, or a one-line summary of each wave."""
    root_path = Path(root).resolve() if root is not None else None
    state = "cached" if result.cached else "ran"
    bits = [result.design, result.analysis, f"corner={result.corner}"]
    if result.mc is not None:
        bits.append(f"mc={result.mc}")
    bits.extend([result.simulator, state, result.sim_hash[:12]])
    lines = []
    if result.simulator == "fake":
        lines.append("fake engine, synthetic data: not a circuit result")
    lines.extend(["  ".join(bits), f"work  {_rel(result.work_dir, root_path)}"])
    if result.overrides:
        rendered = "  ".join(
            f"{key}={format_compact(value)}" for key, value in sorted(result.overrides.items())
        )
        lines.append(f"set   {rendered}")
    lines.append("")
    if result.op is not None:
        lines.extend(_format_op(result.op))
    else:
        lines.extend(_format_waves(result.waves))
    if show_devices:
        lines.append("")
        if result.oppoint is not None and result.oppoint.mos():
            lines.append("devices")
            lines.append(format_device_table(result.oppoint))
        else:
            lines.append("devices  (no MOS operating-point data for this analysis)")
    return "\n".join(lines)


def save_plot(result: SimResult, dest: Path | str | None = None) -> Path:
    """Render a quick matplotlib PNG of ``result.waves`` and return its path."""
    try:
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise AverifError("plotting requires matplotlib (pip install matplotlib)") from exc

    from averif.figures import plot_waves

    title = f"{result.design} — {result.analysis} (corner={result.corner}, {result.simulator})"
    fig = plot_waves(result.waves, title=title, analysis=result.analysis)
    if fig is None:
        raise AverifError(f"analysis {result.analysis!r} returned scalar data only; nothing to plot")
    out = Path(dest) if dest else (result.work_dir / "plot.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        fig.savefig(out, dpi=120, bbox_inches="tight")
    finally:
        plt.close(fig)
    return out


def _engine_name(config: ProjectConfig, simulator: str | None) -> str:
    engine = simulator or config.simulator_default
    if engine not in available_simulators():
        raise PlanError(f"unknown simulator {engine!r}")
    return engine


def _corner_name(config: ProjectConfig, corner: str | None) -> str:
    known = (
        set(config.corner_files)
        | set(config.ngspice_corner_files)
        | set(config.vacask_corner_files)
    )
    if not known:
        known.add(NOMINAL_CORNER)
    if corner is None:
        if not config.corners_default:
            raise PlanError("no default corner; pass corner=")
        corner = config.corners_default[0]
    if corner not in known:
        known_text = ", ".join(sorted(known)) or "(none)"
        raise PlanError(f"unknown corner {corner!r}; known: {known_text}")
    return corner


def _merge_params(design: Design, params: dict[str, Any]) -> tuple[dict[str, float], dict[str, float]]:
    overrides: dict[str, float] = {}
    for key, value in params.items():
        if key not in design.parameters:
            raise PlanError(
                f"unknown parameter {key!r}; add it under [parameters] in design.toml"
            )
        overrides[key] = _parse_param(key, value)
    merged = dict(design.parameters)
    merged.update(overrides)
    return merged, overrides


def _parse_param(key: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise PlanError(f"parameter {key}: expected a number, got {value!r}")
    if isinstance(value, str):
        try:
            return parse_value(value)
        except ValueError as exc:
            raise PlanError(f"parameter {key}: {exc}") from exc
    return float(value)


def _save_tokens(
    config: ProjectConfig, save: list[str] | tuple[str, ...] | None
) -> tuple[str, ...]:
    """Caller list, else ``[simulation] save``, else every node."""
    if save:
        return tuple(save)
    if config.simulation_save:
        return tuple(config.simulation_save)
    return ("*",)


def _resolved_roles(design: Design, save: tuple[str, ...]) -> dict[str, str]:
    """Map roles into the deck, without replacing a ``[parameters]`` value of the same name.

    ``{vdd}`` on the comparator bench is the supply parameter. The role ``vdd``
    is the net. Parameter values win unless the caller explicitly saves that role.
    """
    resolved: dict[str, str] = {}
    for name in design.roles:
        if name in design.parameters:
            continue
        resolved[f"role:{name}"] = design.resolve_role(f"role:{name}")
    for token in save:
        if wants_save_all((token,)):
            continue
        resolved.setdefault(token, design.resolve_role(token))
    return resolved


def _operating_point(waves: dict[str, Wave]) -> dict[str, float] | None:
    if not waves or any(len(wave.y) != 1 for wave in waves.values()):
        return None
    return {name: float(wave.y[0]) for name, wave in waves.items()}


def _rel(path: Path, root: Path | None) -> str:
    resolved = path.resolve()
    if root is not None:
        try:
            return str(resolved.relative_to(root))
        except ValueError:
            pass
    return str(resolved)


def _signal_sort(name: str) -> tuple[int, str]:
    lower = name.lower()
    current = (
        lower.startswith("i(")
        or "#branch" in lower
        or lower.endswith(":p")
        or ":flow(" in lower
    )
    return (1 if current else 0, lower)


def _unit_for(name: str) -> str:
    lower = name.lower()
    if (
        lower.startswith("i(")
        or "#branch" in lower
        or lower.endswith(":p")
        or ":flow(" in lower
    ):
        return "A"
    return "V"


def _format_op(op: dict[str, float]) -> list[str]:
    rows = [
        (name, format_display(value, _unit_for(name)))
        for name, value in sorted(op.items(), key=lambda item: _signal_sort(item[0]))
    ]
    width = max(len("signal"), *(len(name) for name, _value in rows))
    lines = [f"{'signal':<{width}}  value"]
    lines.extend(f"{name:<{width}}  {value}" for name, value in rows)
    return lines


def _format_waves(waves: dict[str, Wave]) -> list[str]:
    header = ("signal", "n", "xmin", "xmax", "ymin", "ymax")
    rows: list[tuple[str, ...]] = []
    for name in sorted(waves, key=_signal_sort):
        wave = waves[name]
        if len(wave.x) == 0 or len(wave.y) == 0:
            rows.append((name, "0", "", "", "", ""))
            continue
        rows.append(
            (
                name,
                str(len(wave.y)),
                format_compact(float(wave.x[0])),
                format_compact(float(wave.x[-1])),
                format_compact(wave.min()),
                format_compact(wave.max()),
            )
        )
    if not rows:
        return ["(no waves)"]
    widths = [
        max(len(header[index]), *(len(row[index]) for row in rows)) for index in range(len(header))
    ]

    def _line(cells: tuple[str, ...]) -> str:
        return "  ".join(cell.ljust(widths[index]) for index, cell in enumerate(cells))

    return [_line(header), *(_line(row) for row in rows)]
