"""@measure, Context (real and trace), Run, Wave, marks, and invalid()."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

import numpy as np

from averif.errors import PlanError
from averif.store.wave_links import slugify
from averif.units import parse_number, parse_value

# Opt-in full waveform dump. Default is selective: only `save=[...]` nets.
# `allpub` emits Spectre `save=allpub` (public schematic nets, skipping internal
# device nodes) and falls back to full save on engines without a public-only mode.
SAVE_ALL_TOKENS = frozenset({"*", "all", "allpub"})


def wants_save_all(save: Iterable[str]) -> bool:
    """True when the measure explicitly requested every signal (`*` / `all` / `allpub`)."""
    return any(str(token).lower() in SAVE_ALL_TOKENS for token in save)


class Invalid:
    """A measure result that is defined but not a number."""

    def __init__(self, reason: str):
        self.reason = reason

    def __repr__(self) -> str:
        return f"invalid({self.reason!r})"


def invalid(reason: str) -> Invalid:
    """Return a non-numeric measure result with a reason."""
    return Invalid(reason)


class DependencyNotReady(Exception):
    """An upstream need or simulation could not be evaluated."""

    def __init__(self, reason: str, sim_hash: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.sim_hash = sim_hash


@dataclass
class FigureDef:
    """A post-aggregation plot registered on a `@measure` function."""

    caption: str
    fn: Callable
    slug: str


@dataclass
class AnalyticDef:
    """A post-aggregation summary table registered on a `@measure` function."""

    title: str
    fn: Callable
    slug: str


def measure(unit: str) -> Callable:
    """Declare the base unit of a measurement function.

    The wrapped function also gains ``.figure(...)`` / ``.analytic(...)``
    registrars for report charts that run after all conditions are aggregated.
    """

    def decorate(fn: Callable) -> Callable:
        fn.unit = unit  # type: ignore[attr-defined]
        fn._averif_figures = []  # type: ignore[attr-defined]
        fn._averif_analytics = []  # type: ignore[attr-defined]

        def figure(*, caption: str, slug: str | None = None) -> Callable:
            def register(plot_fn: Callable) -> Callable:
                fn._averif_figures.append(  # type: ignore[attr-defined]
                    FigureDef(
                        caption=caption,
                        fn=plot_fn,
                        slug=slugify(slug or caption),
                    )
                )
                return plot_fn

            return register

        def analytic(*, title: str, slug: str | None = None) -> Callable:
            def register(table_fn: Callable) -> Callable:
                fn._averif_analytics.append(  # type: ignore[attr-defined]
                    AnalyticDef(
                        title=title,
                        fn=table_fn,
                        slug=slugify(slug or title),
                    )
                )
                return table_fn

            return register

        fn.figure = figure  # type: ignore[attr-defined]
        fn.analytic = analytic  # type: ignore[attr-defined]
        return fn

    return decorate


@dataclass
class Mark:
    kind: str
    label: str
    x0: float | None = None
    x1: float | None = None
    y: float | None = None
    on: str | None = None
    style: str = "measured"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "label": self.label,
            "x0": self.x0,
            "x1": self.x1,
            "y": self.y,
            "on": self.on,
            "style": self.style,
        }


def _log_spaced(x: np.ndarray) -> bool:
    """True for a geometric grid such as an AC decade sweep, where crossings interpolate in log x."""
    if len(x) < 3 or not np.all(x > 0.0):
        return False
    steps = np.diff(np.log(x))
    return bool(steps[0] > 0.0 and np.allclose(steps, steps[0], rtol=1e-2))


class Wave:
    """A real waveform sampled on `x` (time or frequency)."""

    def __init__(self, x: np.ndarray, y: np.ndarray, phase: np.ndarray | None = None):
        self.x = np.asarray(x, dtype=float)
        self.y = np.asarray(y, dtype=float)
        self.phase = None if phase is None else np.asarray(phase, dtype=float)

    def value_at(self, t: Any = None, f: Any = None) -> float:
        target = t if t is not None else f
        if target is None:
            raise ValueError("value_at requires t= or f=")
        if isinstance(target, str):
            target = parse_value(target)
        return float(np.interp(float(target), self.x, self.y))

    def crossing(
        self,
        level: float,
        edge: str = "rising",
        after: float | None = None,
        before: float | None = None,
        occurrence: int = 1,
    ) -> float | None:
        level = float(level)
        x = self.x
        y0, y1 = self.y[:-1], self.y[1:]
        rising = (y0 < level) & (level <= y1)
        falling = (y0 > level) & (level >= y1)
        if edge == "rising":
            mask = rising
        elif edge == "falling":
            mask = falling
        else:
            mask = rising | falling
        index = np.flatnonzero(mask & (y1 != y0))
        frac = (level - y0[index]) / (y1[index] - y0[index])
        if _log_spaced(x):
            lx = np.log(x)
            hits = [float(item) for item in np.exp(lx[index] + frac * (lx[index + 1] - lx[index]))]
        else:
            hits = [float(item) for item in x[index] + frac * (x[index + 1] - x[index])]
        if after is not None:
            hits = [hit for hit in hits if hit >= float(after) - 1e-18]
        if before is not None:
            hits = [hit for hit in hits if hit <= float(before) + 1e-18]
        if len(hits) < occurrence:
            return None
        return hits[occurrence - 1]

    def _window(self, after: float | None, before: float | None) -> np.ndarray:
        keep = np.ones(len(self.x), dtype=bool)
        if after is not None:
            keep &= self.x >= float(after)
        if before is not None:
            keep &= self.x <= float(before)
        if not keep.any():
            raise ValueError(f"empty window after={after} before={before}")
        return keep

    def max(self, after: float | None = None, before: float | None = None) -> float:
        return float(np.max(self.y[self._window(after, before)]))

    def min(self, after: float | None = None, before: float | None = None) -> float:
        return float(np.min(self.y[self._window(after, before)]))

    def x_at_max(self, after: float | None = None, before: float | None = None) -> float:
        keep = self._window(after, before)
        return float(self.x[keep][int(np.argmax(self.y[keep]))])

    def x_at_min(self, after: float | None = None, before: float | None = None) -> float:
        keep = self._window(after, before)
        return float(self.x[keep][int(np.argmin(self.y[keep]))])

    def integral(self, after: float | None = None, before: float | None = None) -> float:
        """Trapezoidal integral of y over x (for example a noise PSD over frequency)."""
        keep = self._window(after, before)
        x, y = self.x[keep], self.y[keep]
        return float(np.sum(0.5 * (y[1:] + y[:-1]) * np.diff(x)))

    def db20(self) -> Wave:
        magnitude = np.maximum(np.abs(self.y), 1e-30)
        return Wave(self.x, 20.0 * np.log10(magnitude))

    def phase_deg(self) -> Wave:
        if self.phase is None:
            return Wave(self.x, np.zeros_like(self.y))
        return Wave(self.x, self.phase)

    def _binary(self, other: Any, op: Callable[[np.ndarray, np.ndarray], np.ndarray]) -> Wave:
        if isinstance(other, Wave):
            if len(self.x) == len(other.x) and np.allclose(self.x, other.x):
                y_other = other.y
                x = self.x
            else:
                y_other = np.interp(self.x, other.x, other.y)
                x = self.x
            return Wave(x, op(self.y, y_other))
        return Wave(self.x, op(self.y, np.asarray(float(other))))

    def __add__(self, other: Any) -> Wave:
        return self._binary(other, lambda a, b: a + b)

    def __radd__(self, other: Any) -> Wave:
        return self.__add__(other)

    def __sub__(self, other: Any) -> Wave:
        return self._binary(other, lambda a, b: a - b)

    def __rsub__(self, other: Any) -> Wave:
        return self._binary(other, lambda a, b: b - a)

    def __mul__(self, other: Any) -> Wave:
        return self._binary(other, lambda a, b: a * b)

    def __rmul__(self, other: Any) -> Wave:
        return self.__mul__(other)

    def __truediv__(self, other: Any) -> Wave:
        return self._binary(other, lambda a, b: a / b)

    def __rtruediv__(self, other: Any) -> Wave:
        return self._binary(other, lambda a, b: b / a)

    def __pow__(self, other: Any) -> Wave:
        return self._binary(other, lambda a, b: a**b)

    def __neg__(self) -> Wave:
        return Wave(self.x, -self.y, self.phase)

    def __abs__(self) -> Wave:
        return Wave(self.x, np.abs(self.y))


class TraceValue:
    """Symbolic number produced while tracing a measure. Not `None`."""

    def __init__(self, label: str = "trace"):
        self.label = label

    def _expr(self, _other: Any = None) -> TraceValue:
        return TraceValue("expr")

    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __truediv__ = __rtruediv__ = _expr
    __pow__ = __rpow__ = _expr

    def __neg__(self) -> TraceValue:
        return self._expr()

    def __abs__(self) -> TraceValue:
        return self._expr()

    def __gt__(self, other: Any) -> bool:
        return True

    def __lt__(self, other: Any) -> bool:
        return False

    def __ge__(self, other: Any) -> bool:
        return True

    def __le__(self, other: Any) -> bool:
        return False

    def __float__(self) -> float:
        return 0.0

    def __format__(self, spec: str) -> str:
        return format(0.0, spec)

    def __bool__(self) -> bool:
        return True


class _TraceAxis:
    """Indexable stand-in for ``wave.y`` and ``wave.phase`` while planning.

    ``averif plan`` runs the measure before any simulator output exists.
    ``wave.y[-1]`` must not raise; it returns a symbolic number, not a sample.
    """

    def __getitem__(self, _item: Any) -> TraceValue:
        return TraceValue("sample")

    def __len__(self) -> int:
        return 2

    def __iter__(self):
        yield TraceValue("sample")
        yield TraceValue("sample")


class TraceWave(TraceValue):
    """Symbolic waveform. Arithmetic and methods return more symbolic values."""

    x = np.array([0.0, 1.0])

    def __init__(self) -> None:
        super().__init__("wave")

    @property
    def y(self) -> _TraceAxis:
        return _TraceAxis()

    @property
    def phase(self) -> _TraceAxis:
        return _TraceAxis()

    def value_at(self, t: Any = None, f: Any = None) -> TraceValue:
        return TraceValue("value")

    def crossing(self, *args: Any, **kwargs: Any) -> TraceValue:
        return TraceValue("crossing")

    def max(self, *args: Any, **kwargs: Any) -> TraceValue:
        return TraceValue("max")

    def min(self, *args: Any, **kwargs: Any) -> TraceValue:
        return TraceValue("min")

    def x_at_max(self, *args: Any, **kwargs: Any) -> TraceValue:
        return TraceValue("x_at_max")

    def x_at_min(self, *args: Any, **kwargs: Any) -> TraceValue:
        return TraceValue("x_at_min")

    def integral(self, *args: Any, **kwargs: Any) -> TraceValue:
        return TraceValue("integral")

    def db20(self) -> TraceWave:
        return self

    def phase_deg(self) -> TraceWave:
        return self

    def _expr(self, _other: Any = None) -> TraceWave:
        return TraceWave()

    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __truediv__ = __rtruediv__ = _expr
    __pow__ = __rpow__ = _expr


class Run:
    """One completed simulation plus the marks a measure attached to it."""

    def __init__(self, waves: dict[str, Wave], sim_hash: str = "", *, oppoint: Any = None):
        self._waves = waves
        self.sim_hash = sim_hash
        self._oppoint = oppoint
        self.marks: list[Mark] = []

    def wave(self, signal_or_role: str, analysis: str | None = None) -> Wave:
        if signal_or_role not in self._waves:
            raise KeyError(f"signal {signal_or_role!r} was not saved")
        return self._waves[signal_or_role]

    def oppoint(self) -> Any:
        """Return device operating-point table (``OpPoint``) from a DC operating-point run."""
        if self._oppoint is None:
            raise RuntimeError("no device operating-point data captured for this run")
        return self._oppoint

    def _mark(self, mark: Mark) -> None:
        self.marks.append(mark)

    def mark_hline(self, y: Any, label: str, on: str | None = None, style: str = "measured") -> None:
        self._mark(Mark("hline", label, y=_as_float(y), on=on, style=style))

    def mark_vline(self, x: Any, label: str, on: str | None = None, style: str = "measured") -> None:
        self._mark(Mark("vline", label, x0=_as_float(x), on=on, style=style))

    def mark_span(
        self, x0: Any, x1: Any, label: str, on: str | None = None, style: str = "measured"
    ) -> None:
        self._mark(Mark("span", label, x0=_as_float(x0), x1=_as_float(x1), on=on, style=style))

    def mark_point(
        self, x: Any, y: Any, label: str, on: str | None = None, style: str = "measured"
    ) -> None:
        self._mark(Mark("point", label, x0=_as_float(x), y=_as_float(y), on=on, style=style))


class TraceDeviceOp:
    """Symbolic ``DeviceOp`` stand-in used while tracing a measure."""

    def __init__(self, name: str = "M0") -> None:
        self.name = name
        self.raw_name = name
        self.model = "mos"
        self.device_type = "nmos"
        self.is_mos = True
        self.region = "SAT"
        self.is_saturated = True
        self.raw: dict[str, Any] = {}
        for attr in (
            "id",
            "vgs",
            "vds",
            "vbs",
            "vth",
            "vdsat",
            "gm",
            "gds",
            "gmb",
            "vov",
            "vds_margin",
            "gm_id",
            "ro",
            "intrinsic_gain",
        ):
            setattr(self, attr, TraceValue(attr))


class TraceOpPoint:
    """Symbolic ``OpPoint`` stand-in used while tracing a measure."""

    def mos(self) -> list[TraceDeviceOp]:
        return [TraceDeviceOp("M0")]

    def names(self) -> list[str]:
        return ["M0"]

    def device(self, name: str) -> TraceDeviceOp:
        return TraceDeviceOp(name)

    def __getitem__(self, name: str) -> TraceDeviceOp:
        return TraceDeviceOp(name)

    def __contains__(self, _name: object) -> bool:
        return True

    def __len__(self) -> int:
        return 1

    def __iter__(self):
        return iter(["M0"])

    def min_vds_margin(self, devices: Any = None) -> tuple[str, TraceValue]:
        name = str(devices[0]) if devices else "M0"
        return name, TraceValue("vds_margin")


class TraceRun:
    """Run stand-in used while planning. Waves are symbolic."""

    def __init__(self, save: tuple[str, ...]):
        self._save = set(save)
        self.marks: list[Mark] = []

    def wave(self, signal_or_role: str, analysis: str | None = None) -> TraceWave:
        if not wants_save_all(self._save) and signal_or_role not in self._save:
            raise KeyError(f"signal {signal_or_role!r} was not saved")
        return TraceWave()

    def oppoint(self) -> TraceOpPoint:
        return TraceOpPoint()

    def mark_hline(self, *args: Any, **kwargs: Any) -> None:
        return None

    def mark_vline(self, *args: Any, **kwargs: Any) -> None:
        return None

    def mark_span(self, *args: Any, **kwargs: Any) -> None:
        return None

    def mark_point(self, *args: Any, **kwargs: Any) -> None:
        return None


def _as_float(value: Any) -> float:
    if isinstance(value, TraceValue):
        return 0.0
    return float(value)


@dataclass
class SimTemplate:
    """A simulation observed while tracing a measure."""

    analysis: str
    testbench_key: str
    testbench: str
    corner: str
    mc: int | None
    save: tuple[str, ...]
    param_names: tuple[str, ...]
    routed_simulator: str
    search: bool = False


@dataclass
class TraceRecord:
    sims: list[SimTemplate] = field(default_factory=list)
    needs: list[tuple[Callable, dict[str, Any]]] = field(default_factory=list)


class NeedProxy(TraceValue):
    """Symbolic result of ctx.need during planning. Supports arithmetic."""

    def __init__(self) -> None:
        super().__init__("need")


def run_bisect(
    predicate: Callable[[float], bool],
    lo: Any,
    hi: Any,
    tol: Any,
    max_iter: int = 30,
) -> float | Invalid:
    """Bisection search. Returns invalid() when the endpoints do not bracket."""
    lo_v = parse_number(lo)
    hi_v = parse_number(hi)
    tol_v = parse_number(tol)
    if hi_v < lo_v:
        lo_v, hi_v = hi_v, lo_v
    lo_flag = bool(predicate(lo_v))
    hi_flag = bool(predicate(hi_v))
    if lo_flag == hi_flag:
        return invalid("endpoints do not bracket a transition")
    for _ in range(max_iter):
        if hi_v - lo_v <= tol_v:
            break
        mid = (lo_v + hi_v) / 2.0
        if bool(predicate(mid)) == hi_flag:
            hi_v = mid
        else:
            lo_v = mid
    return (lo_v + hi_v) / 2.0


class Context:
    """Per-condition handle passed into a measure.

    `mode="trace"` records sim and need calls and returns symbolic values.
    `mode="real"` evaluates them. The runner installs `sim_handler` and `need_handler`.
    """

    def __init__(
        self,
        *,
        mode: str,
        params: dict[str, float],
        settings: dict[str, Any] | None = None,
        corner: str = "tt",
        mc: int | None = None,
        design: Any = None,
        project: Any = None,
        routed_for: Callable[[str], str] | None = None,
        sim_handler: Callable[..., Run] | None = None,
        need_handler: Callable[..., float] | None = None,
        trace: TraceRecord | None = None,
    ):
        self.mode = mode
        self._params = dict(params)
        self._settings = dict(settings or {})
        self.corner = corner
        self.mc = mc
        self.design = design
        self.project = project
        self._routed_for = routed_for
        self._sim_handler = sim_handler
        self._need_handler = need_handler
        self.trace = trace if trace is not None else TraceRecord()
        self.runs: list[Run] = []
        # Hashes of sims that failed before a Run was returned. The result row
        # keeps them so `averif why` can open sim.log.
        self.failed_sims: list[str] = []
        # Depth counter > 0 while evaluating inside ctx.bisect() so chunked MC
        # never wastes a multi-run chunk on one-off bisection trial parameters.
        self._in_search: int = 0

    def param(self, name: str) -> float:
        if name not in self._params:
            raise KeyError(f"unknown parameter {name!r}")
        return float(self._params[name])

    def setting(self, name: str) -> Any:
        return self._settings[name]

    def need(self, measure_fn: Callable, **overrides: Any) -> Any:
        if self.mode == "trace":
            self.trace.needs.append((measure_fn, dict(overrides)))
            return NeedProxy()
        if self._need_handler is None:
            raise DependencyNotReady(f"no evaluator for {measure_fn.__name__}")
        try:
            return self._need_handler(measure_fn, overrides)
        except DependencyNotReady as exc:
            self._note_failed(exc.sim_hash)
            raise

    def sim(
        self,
        analysis: str,
        params: dict[str, Any] | None = None,
        save: list[str] | tuple[str, ...] = (),
        tb: str | None = None,
        extra: Any = (),
        files: Any = None,
    ) -> Any:
        if extra:
            raise PlanError("Context.sim(..., extra=...) is not implemented")
        if files:
            raise PlanError("Context.sim(..., files=...) is not implemented")
        explicit = dict(params or {})
        save_tuple = tuple(save)
        if self.design is not None:
            for name in explicit:
                if name not in self.design.parameters:
                    raise KeyError(f"unknown parameter {name!r}")
            for token in save_tuple:
                self.design.resolve_role(token)
            if tb is not None:
                if tb not in self.design.testbenches:
                    raise KeyError(f"unknown testbench {tb!r}")
            elif analysis not in self.design.analyses:
                raise KeyError(f"unknown analysis {analysis!r}")
        if self.mode == "trace":
            key, path = (
                self.design.testbench_for(analysis, tb=tb)
                if tb is not None
                else self.design.testbench_for(analysis)
            )
            routed = self._routed_for(analysis, tb) if self._routed_for else "fake"
            self.trace.sims.append(
                SimTemplate(
                    analysis=analysis,
                    testbench_key=key,
                    testbench=str(path),
                    corner=self.corner,
                    mc=self.mc,
                    save=save_tuple,
                    param_names=tuple(sorted(explicit)),
                    routed_simulator=routed,
                )
            )
            return TraceRun(save_tuple)
        if self._sim_handler is None:
            raise DependencyNotReady(f"no simulator for analysis {analysis}")
        try:
            run = self._sim_handler(analysis, explicit, save_tuple, tb)
        except DependencyNotReady as exc:
            self._note_failed(exc.sim_hash)
            raise
        self.runs.append(run)
        return run

    def _note_failed(self, sim_hash: str | None) -> None:
        if sim_hash and sim_hash not in self.failed_sims:
            self.failed_sims.append(sim_hash)

    def bisect(
        self,
        predicate: Callable[[Any], bool],
        lo: Any,
        hi: Any,
        tol: Any,
        max_iter: int = 30,
    ) -> Any:
        if self.mode == "trace":
            predicate(TraceValue("trial"))
            if self.trace.sims:
                self.trace.sims[-1].search = True
            return TraceValue("bisect")
        self._in_search += 1
        try:
            return run_bisect(predicate, lo, hi, tol, max_iter=max_iter)
        finally:
            self._in_search -= 1

    @property
    def marks(self) -> list[Mark]:
        collected: list[Mark] = []
        for run in self.runs:
            collected.extend(run.marks)
        return collected
