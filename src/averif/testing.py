"""SyntheticContext and helpers for license-free measure tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import numpy as np

from averif.measure import Run, Wave, run_bisect
from averif.oppoint import OpPoint, oppoint_from_dict
from averif.units import parse_value


class SyntheticContext:
    """Context stand-in that replays caller-supplied waveforms, operating points, and needs.

    ``needs`` maps a measure to a value, or to a callable receiving the
    ``ctx.need`` overrides as keyword arguments (``lambda trim_code, **_: ...``).
    ``waves`` is a dict of ``(x, y)`` pairs, or a callable
    ``(analysis, params) -> dict`` so a bisection can see its trial value.
    ``oppoint`` is an ``OpPoint``, a ``{device: {param: val}}`` mapping, or a
    callable ``(analysis, params) -> OpPoint | dict``.
    """

    def __init__(
        self,
        params: dict[str, Any] | None = None,
        needs: dict[Callable, Any] | None = None,
        waves: dict[str, tuple[Any, Any]] | Callable[[str, dict], dict] | None = None,
        settings: dict[str, Any] | None = None,
        corner: str = "tt",
        mc: int | None = None,
        oppoint: OpPoint | dict[str, dict[str, Any]] | Callable[[str, dict], Any] | None = None,
    ):
        self._params = dict(params or {})
        self._needs = dict(needs or {})
        self._settings = dict(settings or {})
        self.corner = corner
        self.mc = mc
        if callable(waves):
            self._wave_fn: Callable[[str, dict], dict] | None = waves
            self._waves: dict[str, Wave] = {}
        else:
            self._wave_fn = None
            self._waves = {name: _as_wave(pair) for name, pair in (waves or {}).items()}
        self._oppoint = oppoint
        self.last_run: Run | None = None
        self.runs: list[Run] = []
        self.sim_calls: list[tuple[str, dict]] = []

    def param(self, name: str) -> float:
        value = self._params[name]
        if isinstance(value, str):
            return parse_value(value)
        return float(value)

    def setting(self, name: str) -> Any:
        return self._settings[name]

    def need(self, measure_fn: Callable, **overrides: Any) -> Any:
        if measure_fn not in self._needs:
            raise KeyError(f"synthetic context has no need value for {measure_fn.__name__}")
        value = self._needs[measure_fn]
        if callable(value):
            return value(**overrides)
        return value

    def sim(
        self,
        analysis: str,
        params: dict[str, Any] | None = None,
        save: list[str] | tuple[str, ...] = (),
        tb: str | None = None,
        extra: Any = (),
        files: Any = None,
    ) -> Run:
        explicit = dict(params or {})
        self.sim_calls.append((analysis, explicit))
        if self._wave_fn is not None:
            waves = {name: _as_wave(pair) for name, pair in self._wave_fn(analysis, explicit).items()}
        else:
            waves = self._waves
        missing = [token for token in save if token not in waves and token not in ("*", "all")]
        if missing:
            raise KeyError(f"synthetic waveforms missing {missing}")
        selected = {token: waves[token] for token in save if token in waves} or waves
        op = _as_oppoint(self._oppoint, analysis, explicit)
        run = Run(selected, oppoint=op)
        self.last_run = run
        self.runs.append(run)
        return run

    def bisect(
        self,
        predicate: Callable[[Any], bool],
        lo: Any,
        hi: Any,
        tol: Any,
        max_iter: int = 30,
    ) -> Any:
        return run_bisect(predicate, lo, hi, tol, max_iter=max_iter)


def _as_wave(value: Any) -> Wave:
    if isinstance(value, Wave):
        return value
    if isinstance(value, (tuple, list)) and len(value) == 3:
        return Wave(
            np.asarray(value[0], dtype=float),
            np.asarray(value[1], dtype=float),
            np.asarray(value[2], dtype=float),
        )
    if isinstance(value, (tuple, list)) and len(value) == 2:
        return Wave(np.asarray(value[0], dtype=float), np.asarray(value[1], dtype=float))
    raise TypeError(f"synthetic wave must be Wave or (x, y[, phase]), got {type(value)!r}")


def _as_oppoint(value: Any, analysis: str, params: dict) -> OpPoint | None:
    if value is None:
        return None
    if callable(value):
        value = value(analysis, params)
    if value is None or isinstance(value, OpPoint):
        return value
    if isinstance(value, dict):
        return oppoint_from_dict(value)
    raise TypeError(f"synthetic oppoint must be OpPoint or dict, got {type(value)!r}")


def load_project_for_test(project_dir: Path):
    """Load a project directory and return an object with `.plan(design)`."""
    from averif.planner import LoadedProject

    return LoadedProject(Path(project_dir))
