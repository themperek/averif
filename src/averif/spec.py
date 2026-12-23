"""Pure-Python Spec, Check, Limit, and MonteCarlo definitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from averif.errors import PlanError
from averif.units import parse_quantity


@dataclass
class Limit:
    """A numeric bound. `value` is in the base SI unit of `unit`."""

    op: str
    value: float
    unit: str
    text: str
    high: float | None = None
    high_text: str = ""

    def display(self) -> str:
        if self.op == "gt":
            return f"> {self.text}"
        if self.op == "ge":
            return f">= {self.text}"
        if self.op == "lt":
            return f"< {self.text}"
        if self.op == "le":
            return f"<= {self.text}"
        return f"in [{self.text}, {self.high_text}]"

    def margin_pct(self, measured: float) -> float:
        """Signed relative margin. Positive means the measured value passes."""
        if self.op in ("gt", "ge"):
            denom = abs(self.value) if self.value != 0 else 1.0
            return (measured - self.value) / denom * 100.0
        if self.op in ("lt", "le"):
            denom = abs(self.value) if self.value != 0 else 1.0
            return (self.value - measured) / denom * 100.0
        if self.high is None:
            return 0.0
        if self.value <= measured <= self.high:
            room = min(measured - self.value, self.high - measured)
            span = abs(self.high - self.value) or 1.0
            return room / span * 100.0
        if measured < self.value:
            denom = abs(self.value) or 1.0
            return (measured - self.value) / denom * 100.0
        denom = abs(self.high) or 1.0
        return (self.high - measured) / denom * 100.0

    def passes(self, measured: float) -> bool:
        if self.op == "gt":
            return measured > self.value
        if self.op == "ge":
            return measured >= self.value
        if self.op == "lt":
            return measured < self.value
        if self.op == "le":
            return measured <= self.value
        if self.high is None:
            return False
        return self.value <= measured <= self.high

    def inferred_worst(self) -> str:
        if self.op in ("gt", "ge"):
            return "min"
        if self.op in ("lt", "le"):
            return "max"
        return "all"


def _limit(op: str, text: str) -> Limit:
    try:
        value, unit = parse_quantity(text)
    except ValueError as exc:
        raise PlanError(str(exc)) from exc
    return Limit(op=op, value=value, unit=unit or "", text=str(text).strip())


def gt(text: str) -> Limit:
    return _limit("gt", text)


def ge(text: str) -> Limit:
    return _limit("ge", text)


def lt(text: str) -> Limit:
    return _limit("lt", text)


def le(text: str) -> Limit:
    return _limit("le", text)


def in_range(low: str, high: str) -> Limit:
    left = _limit("in_range", low)
    right = _limit("in_range", high)
    if left.unit != right.unit:
        raise PlanError(f"in_range units differ: {left.unit!r} vs {right.unit!r}")
    return Limit(
        op="in_range",
        value=left.value,
        unit=left.unit,
        text=left.text,
        high=right.value,
        high_text=right.text,
    )


MC_VARIATIONS = frozenset({"mismatch", "process", "all"})
MC_STATS = frozenset({"std", "mean", "min", "max", "mean+3std"})


@dataclass
class MonteCarlo:
    """Monte Carlo campaign settings for one check.

    ``variations`` selects the PDK statistics block (Spectre ``montecarlo
    variations=…``). Default ``mismatch`` = local device mismatch only.
    ngspice currently supports ``mismatch`` only (via the ``mc`` corner);
    ``process`` / ``all`` raise at render time on that engine.

    ``seed`` (default 42) is emitted to the simulator as the base seed,
    pinning sample *i* to a stable realization across bisect trials and
    reruns — one process per sample cannot draw distinct samples from the
    simulator RNG default alone. Set ``seed=None`` to leave the simulator
    RNG untouched (samples may then repeat across processes).
    """

    samples: int
    chunk: int = 25
    stat: str = "std"
    at: str | None = None
    cpk: bool = False
    ci: float | None = 0.95
    variations: str = "mismatch"
    seed: int | None = 42

    def __post_init__(self) -> None:
        if self.samples < 1:
            raise PlanError(f"MonteCarlo.samples must be >= 1, got {self.samples}")
        if self.chunk < 1:
            raise PlanError(f"MonteCarlo.chunk must be >= 1, got {self.chunk}")
        if self.stat not in MC_STATS:
            raise PlanError(f"MonteCarlo.stat must be one of {sorted(MC_STATS)}, got {self.stat!r}")
        if self.variations not in MC_VARIATIONS:
            raise PlanError(
                f"MonteCarlo.variations must be one of {sorted(MC_VARIATIONS)}, "
                f"got {self.variations!r}"
            )
        if self.seed is not None and self.seed < 0:
            raise PlanError(f"MonteCarlo.seed must be >= 0, got {self.seed!r}")


@dataclass
class Check:
    id: str
    text: str
    measure: Callable
    args: dict = field(default_factory=dict)
    limit: Limit | None = None
    over: dict = field(default_factory=dict)
    points: list = field(default_factory=list)
    fixed: dict = field(default_factory=dict)
    corners: list[str] | None = None
    worst: str | None = None
    mc: MonteCarlo | None = None
    requires: list = field(default_factory=list)
    informative: bool = False
    status: str = "confirmed"
    tags: list[str] = field(default_factory=list)
    plot: bool = True

    @property
    def measure_name(self) -> str:
        return measure_name(self.measure)


def measure_name(fn: Callable) -> str:
    """Stable display name for a measure function (`lib.dc_gain`, `prop_delay`)."""
    module = getattr(fn, "__module__", "")
    if module.endswith(".lib") or module == "averif.lib" or module.rsplit(".", 1)[-1] == "lib":
        return f"lib.{fn.__name__}"
    return fn.__name__


class Spec:
    """A named collection of checks declared in spec.py."""

    def __init__(self, title: str):
        self.title = title
        self.checks: list[Check] = []

    def check(
        self,
        *,
        id: str,
        text: str,
        measure: Callable,
        args: dict | None = None,
        limit: Limit | None = None,
        over: dict | None = None,
        points: list | None = None,
        fixed: dict | None = None,
        corners: list[str] | None = None,
        worst: str | None = None,
        mc: MonteCarlo | None = None,
        requires: list | None = None,
        informative: bool = False,
        status: str = "confirmed",
        tags: list[str] | None = None,
        plot: bool = True,
    ) -> Check:
        if any(existing.id == id for existing in self.checks):
            raise PlanError(f"duplicate check id {id!r}")
        if limit is None and not informative:
            raise PlanError(f"check {id}: limit is required unless informative=True")
        tag_list = [str(tag).strip() for tag in (tags or []) if str(tag).strip()]
        item = Check(
            id=id,
            text=text,
            measure=measure,
            args=dict(args or {}),
            limit=limit,
            over=dict(over or {}),
            points=list(points or []),
            fixed=dict(fixed or {}),
            corners=list(corners) if corners is not None else None,
            worst=worst,
            mc=mc,
            requires=list(requires or []),
            informative=informative,
            status=status,
            tags=tag_list,
            plot=plot,
        )
        self.checks.append(item)
        return item
