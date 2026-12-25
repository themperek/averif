"""Lightweight ngspice binary `.raw` reader (no spicelib required)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np


def read_raw(path: Path) -> dict[str, Any]:
    """Parse an ngspice binary or ASCII `.raw` file into named arrays.

    Returns a dict with keys:
    - ``x_name``: independent variable name (``frequency``, ``time``, or ``op``)
    - ``x``: 1-D float array
    - ``signals``: mapping of variable name → real magnitude array
    - ``phase_deg``: mapping of variable name → phase in degrees (complex only)
    - ``flags``: raw Flags line
    - ``variables``: ordered variable names
    """
    path = Path(path)
    data = path.read_bytes()
    marker = b"Binary:\n"
    idx = data.find(marker)
    if idx < 0:
        marker = b"Binary:\r\n"
        idx = data.find(marker)
    if idx < 0:
        return _read_ascii_raw(path)

    header = data[:idx].decode("latin-1", errors="replace")
    offset = idx + len(marker)
    meta, variables = _parse_header(header)
    nvars = int(meta["nvars"])
    npoints = int(meta["npoints"])
    complex_ = "complex" in meta.get("flags", "").lower()
    blob = np.frombuffer(data[offset:], dtype="<f8")
    expected = npoints * nvars * (2 if complex_ else 1)
    if blob.size < expected:
        raise ValueError(f"{path}: expected {expected} doubles, got {blob.size}")
    blob = blob[:expected]

    if complex_:
        shaped = blob.reshape(npoints, nvars, 2)
        values = shaped[:, :, 0] + 1j * shaped[:, :, 1]
    else:
        values = blob.reshape(npoints, nvars)

    return _pack_arrays(meta, variables, values, complex_=complex_)


def _read_ascii_raw(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="latin-1", errors="replace")
    if "Values:" not in text:
        raise ValueError(f"{path}: not a recognized ngspice .raw file")
    header, _, body = text.partition("Values:")
    meta, variables = _parse_header(header)
    nvars = int(meta["nvars"])
    npoints = int(meta["npoints"])
    complex_ = "complex" in meta.get("flags", "").lower()
    tokens: list[str] = []
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        tokens.extend(stripped.split())
    # Values section: point-index then nvars (or 2*nvars) numbers, repeated.
    values = np.zeros((npoints, nvars), dtype=complex if complex_ else float)
    cursor = 0
    for point in range(npoints):
        if cursor >= len(tokens):
            break
        # Standard ASCII: "0\tvalue0" or "0\n\tvalue0" — skip point index when present.
        if tokens[cursor].isdigit() and int(tokens[cursor]) == point:
            cursor += 1
        for var_i in range(nvars):
            if complex_:
                real = float(tokens[cursor])
                imag = float(tokens[cursor + 1])
                values[point, var_i] = real + 1j * imag
                cursor += 2
            else:
                values[point, var_i] = float(tokens[cursor])
                cursor += 1
    return _pack_arrays(meta, variables, values, complex_=complex_)


def _parse_header(header: str) -> tuple[dict[str, str], list[str]]:
    meta: dict[str, str] = {}
    variables: list[str] = []
    in_vars = False
    for line in header.splitlines():
        if line.startswith("Flags:"):
            meta["flags"] = line.split(":", 1)[1].strip()
        elif line.startswith("No. Variables:"):
            meta["nvars"] = line.split(":", 1)[1].strip()
        elif line.startswith("No. Points:"):
            meta["npoints"] = line.split(":", 1)[1].strip()
        elif line.startswith("Plotname:"):
            meta["plotname"] = line.split(":", 1)[1].strip()
        elif line.startswith("Variables:"):
            in_vars = True
        elif in_vars:
            parts = line.strip().split()
            if parts and parts[0].isdigit() and len(parts) >= 2:
                variables.append(parts[1].strip())
    if "nvars" not in meta or "npoints" not in meta:
        raise ValueError("raw header missing No. Variables / No. Points")
    if len(variables) != int(meta["nvars"]):
        raise ValueError(f"raw header lists {len(variables)} variables, expected {meta['nvars']}")
    return meta, variables


def _pack_arrays(
    meta: dict[str, str],
    variables: list[str],
    values: np.ndarray,
    *,
    complex_: bool,
) -> dict[str, Any]:
    x_name = variables[0] if variables else "x"
    plot = meta.get("plotname", "").lower()
    npoints = values.shape[0] if values.ndim == 2 else (1 if values.size else 0)
    is_op = npoints == 1 and (
        "operating" in plot
        or plot.strip() in {"op", "op analysis"}
        or x_name.lower() not in {"time", "frequency", "freq", "sweep", "v-sweep", "i-sweep"}
    )
    if is_op:
        x_name = "op"
        x = np.array([0.0], dtype=float)
        start = 0
    else:
        x = np.asarray(np.real(values[:, 0]), dtype=float)
        start = 1

    signals: dict[str, np.ndarray] = {}
    phase_deg: dict[str, np.ndarray] = {}
    for index, name in enumerate(variables):
        if index < start and x_name != "op":
            continue
        column = values[:, index] if values.ndim == 2 else values[index]
        if complex_:
            signals[name] = np.asarray(np.abs(column), dtype=float)
            phase_deg[name] = np.asarray(np.angle(column, deg=True), dtype=float)
        else:
            signals[name] = np.asarray(np.real(column), dtype=float)
        if x_name == "op":
            # Single-point OP: keep length-1 vectors.
            if signals[name].ndim == 0:
                signals[name] = np.asarray([float(signals[name])], dtype=float)
            if name in phase_deg and phase_deg[name].ndim == 0:
                phase_deg[name] = np.asarray([float(phase_deg[name])], dtype=float)

    if x_name == "op" and len(x) != 1:
        x = np.array([0.0], dtype=float)

    return {
        "x_name": x_name,
        "x": x,
        "signals": signals,
        "phase_deg": phase_deg,
        "flags": meta.get("flags", ""),
        "variables": variables,
        "plotname": meta.get("plotname", ""),
    }
