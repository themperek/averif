"""Resolve wave directories and raw/PSF waveform files for a check (including cache hits)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from averif.errors import PlanError
from averif.sim.psf import find_analysis_files
from averif.store.runs import RunStore, infer_store_root
from averif.store.table import unpack_sims
from averif.units import format_compact


def collect_check_waves(
    invocation: Path,
    check_id: str,
    *,
    store_path: Path | None = None,
    corner: str | None = None,
    mc: int | None = None,
) -> list[dict[str, Any]]:
    """Return resolved wave records for ``check_id`` in ``invocation``.

    Follows ``store/sim_index.jsonl`` via ``RunStore`` so cached runs whose
    ``waves/`` live in an earlier invocation still resolve cleanly. For chunked
    Spectre MC sims, resolves the exact ``mcAverif-<mc>_...`` PSF file.
    """
    invocation = Path(invocation).resolve()
    check_id = check_id.strip()
    if not check_id:
        raise PlanError("averif waves needs a check id")
    parquet = invocation / "results.parquet"
    if not parquet.is_file():
        raise PlanError(f"{invocation} has no results.parquet")
    all_rows = pd.read_parquet(parquet).to_dict(orient="records")
    rows = [row for row in all_rows if str(row.get("check") or "") == check_id]
    if not rows:
        raise PlanError(f"no check {check_id} in {invocation.name}")

    if corner is not None:
        rows = [row for row in rows if str(row.get("cond.corner") or "") == corner]
    if mc is not None:
        rows = [row for row in rows if _as_int(row.get("cond.mc")) == int(mc)]
    if not rows:
        filt = ", ".join(
            part
            for part in (
                f"corner={corner}" if corner is not None else "",
                f"mc={mc}" if mc is not None else "",
            )
            if part
        )
        raise PlanError(f"no conditions for check {check_id} matching {filt} in {invocation.name}")

    store = RunStore(infer_store_root(invocation, store_path) or invocation.parent)
    entries: list[dict[str, Any]] = []
    for row in rows:
        row_corner = "" if _missing(row.get("cond.corner")) else str(row.get("cond.corner"))
        row_mc = _as_int(row.get("cond.mc"))
        axes = _row_axes(row)
        hashes = _row_sim_hashes(row, all_rows)
        for sim_hash in hashes:
            record = store.record(sim_hash)
            work_dir = record.path.resolve() if record is not None else None
            raw_dir = record.raw_dir.resolve() if record is not None else None
            wave_files = _resolve_wave_files(raw_dir, mc_index=row_mc) if raw_dir is not None else []
            deck = _find_deck(work_dir) if work_dir is not None else None
            log = record.log_path.resolve() if (record is not None and record.log_path.is_file()) else None
            cached_from = _cached_from_invocation(work_dir, invocation) if work_dir is not None else None
            entries.append(
                {
                    "check": check_id,
                    "corner": row_corner,
                    "mc": row_mc,
                    "axes": axes,
                    "status": str(row.get("status") or ""),
                    "sim_hash": sim_hash,
                    "work_dir": str(work_dir) if work_dir is not None else "",
                    "raw_dir": str(raw_dir) if raw_dir is not None else "",
                    "wave_files": [str(path) for path in wave_files],
                    "primary_wave": str(wave_files[0]) if wave_files else (str(raw_dir) if raw_dir else ""),
                    "deck": str(deck) if deck is not None else "",
                    "log": str(log) if log is not None else "",
                    "cached_from": cached_from or "",
                }
            )
    return entries


def format_check_waves(
    invocation: Path,
    check_id: str,
    entries: list[dict[str, Any]],
    *,
    raw_only: bool = False,
    as_json: bool = False,
) -> str:
    """Format resolved wave records for human reading, ``--raw`` paths, or ``--json``."""
    if as_json:
        return json.dumps(entries, indent=2)
    if raw_only:
        seen: set[str] = set()
        paths: list[str] = []
        for item in entries:
            target = item.get("primary_wave") or item.get("raw_dir") or ""
            if target and target not in seen:
                seen.add(target)
                paths.append(target)
        return "\n".join(paths)

    lines = [f"{check_id}  ({len(entries)} sim(s), invocation={Path(invocation).name})"]
    if not entries:
        lines.append("  (no simulations recorded)")
        return "\n".join(lines)
    for item in entries:
        cond = _format_condition(item)
        tag = f"  [cached from {item['cached_from']}]" if item.get("cached_from") else ""
        lines.append(f"  {cond}  {item['sim_hash'][:12]}{tag}")
        if item.get("work_dir"):
            lines.append(f"    work  {item['work_dir']}")
        if item.get("wave_files"):
            for path in item["wave_files"]:
                lines.append(f"    wave  {path}")
        elif item.get("raw_dir"):
            lines.append(f"    raw   {item['raw_dir']}")
    return "\n".join(lines)


def _resolve_wave_files(raw_dir: Path, *, mc_index: int | None = None) -> list[Path]:
    """Return ordered primary waveform file(s) inside ``raw_dir``."""
    if not raw_dir.is_dir():
        return []
    psf_map = find_analysis_files(raw_dir, mc_index=mc_index)
    ordered: list[Path] = []
    for kind in ("tran", "ac", "stb", "noise", "dc", "oppoint"):
        if kind in psf_map:
            path = psf_map[kind].resolve()
            if path not in ordered:
                ordered.append(path)
    if ordered:
        return ordered
    for pattern in ("*.raw", "waves.npz"):
        for path in sorted(raw_dir.glob(pattern)):
            if path.is_file():
                ordered.append(path.resolve())
    return ordered


def _find_deck(work_dir: Path) -> Path | None:
    for name in ("top.scs", "top.cir", "fake_request.json"):
        candidate = work_dir / name
        if candidate.is_file():
            return candidate.resolve()
    return None


def _cached_from_invocation(work_dir: Path, current_invocation: Path) -> str | None:
    try:
        work_dir.relative_to(current_invocation)
        return None
    except ValueError:
        pass
    for parent in work_dir.parents:
        if parent.parent.name == "invocations":
            return parent.name
    return None


def _row_sim_hashes(row: dict[str, Any], all_rows: list[dict[str, Any]]) -> list[str]:
    own = unpack_sims(row.get("sims"))
    if own:
        return own
    found: list[str] = []
    for other in all_rows:
        if str(other.get("check") or ""):
            continue
        hashes = unpack_sims(other.get("sims"))
        if not hashes or not _compatible_conditions(row, other):
            continue
        for h in hashes:
            if h not in found:
                found.append(h)
    return found


def _compatible_conditions(row: dict[str, Any], other: dict[str, Any]) -> bool:
    keys = {str(k) for k in row if str(k).startswith("cond.")}
    keys.update(str(k) for k in other if str(k).startswith("cond."))
    for key in keys:
        left = row.get(key)
        right = other.get(key)
        if _missing(left) or _missing(right):
            continue
        if key == "cond.mc":
            if _as_int(left) != _as_int(right):
                return False
            continue
        if _show_value(left) != _show_value(right):
            return False
    return True


def _row_axes(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in sorted(name for name in row if str(name).startswith("cond.")):
        if key in ("cond.corner", "cond.mc"):
            continue
        value = row.get(key)
        if _missing(value):
            continue
        if isinstance(value, (np.floating, np.integer)):
            value = value.item()
        out[str(key)[5:]] = value
    return out


def _format_condition(item: dict[str, Any]) -> str:
    parts: list[str] = []
    if item.get("corner"):
        parts.append(f"corner={item['corner']}")
    if item.get("mc") is not None:
        parts.append(f"mc={item['mc']}")
    for key, value in sorted((item.get("axes") or {}).items()):
        parts.append(f"{key}={_show_value(value)}")
    return "  ".join(parts) if parts else "(nominal)"


def _missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict, bytes, np.ndarray)):
        return False
    try:
        res = pd.isna(value)
    except (TypeError, ValueError):
        return False
    return bool(res) if isinstance(res, bool) else False


def _as_int(value: Any) -> int | None:
    if _missing(value):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _show_value(value: Any) -> str:
    if isinstance(value, (bool, np.bool_)):
        return "true" if bool(value) else "false"
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if number.is_integer():
            return str(int(number))
        return format_compact(number)
    return str(value)
