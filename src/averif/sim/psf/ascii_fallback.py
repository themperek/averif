"""Legacy lightweight Spectre psfascii reader (fallback when psf-parser fails)."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

_COMPLEX = re.compile(
    r'"([^"]+)"\s+\(\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s+'
    r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*\)"
)
_REAL = re.compile(
    r'"([^"]+)"\s+(?:\"[^\"]*\"\s+)?'
    r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
)


def read_psfascii(path: Path) -> dict[str, np.ndarray]:
    """Parse a Spectre psfascii file into named float arrays.

    Complex traces become magnitude arrays; phase_deg is stored as
    ``<name>__phase_deg`` when the source values were complex.
    Sweep variables such as ``freq`` / ``time`` are included under their names.
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if "VALUE" not in text:
        return {}
    body = text.split("VALUE", 1)[1]
    if "\nEND" in body:
        body = body.split("\nEND", 1)[0]

    if re.search(r'(?m)^"freq"\s+', body) or re.search(r'(?m)^"time"\s+', body):
        return _parse_sweep(body)
    return _parse_dc(body)


def _parse_dc(body: str) -> dict[str, np.ndarray]:
    values: dict[str, np.ndarray] = {}
    for match in _REAL.finditer(body):
        name, number = match.group(1), float(match.group(2))
        if name in ("units",):
            continue
        values[name] = np.asarray([number], dtype=float)
    return values


def _parse_sweep(body: str) -> dict[str, np.ndarray]:
    sweep_name = "freq" if re.search(r'(?m)^"freq"\s+', body) else "time"
    points: list[dict[str, complex | float]] = []
    current: dict[str, complex | float] | None = None
    for line in body.splitlines():
        line = line.strip()
        if not line or line.startswith("PROP"):
            continue
        if line.startswith(f'"{sweep_name}"'):
            if current:
                points.append(current)
            try:
                value = float(line.split(None, 1)[1])
            except (IndexError, ValueError):
                continue
            current = {sweep_name: value}
            continue
        if current is None:
            continue
        cmatch = _COMPLEX.match(line)
        if cmatch:
            current[cmatch.group(1)] = complex(float(cmatch.group(2)), float(cmatch.group(3)))
            continue
        rmatch = _REAL.match(line)
        if rmatch and rmatch.group(1) != sweep_name:
            current[rmatch.group(1)] = float(rmatch.group(2))
    if current:
        points.append(current)
    if not points:
        return {}

    names = sorted({key for point in points for key in point if key != sweep_name})
    out: dict[str, np.ndarray] = {
        sweep_name: np.asarray([float(point[sweep_name]) for point in points], dtype=float)
    }
    for name in names:
        series = [point.get(name, 0.0) for point in points]
        if any(isinstance(item, complex) for item in series):
            complex_series = [complex(item) for item in series]
            out[name] = np.asarray([abs(item) for item in complex_series], dtype=float)
            out[f"{name}__phase_deg"] = np.asarray(
                [np.angle(item, deg=True) for item in complex_series], dtype=float
            )
        else:
            out[name] = np.asarray([float(item) for item in series], dtype=float)
    return out
