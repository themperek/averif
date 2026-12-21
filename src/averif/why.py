"""Explain why a check failed or was not evaluated."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from averif.checks import blocking_requires
from averif.errors import PlanError
from averif.executor.events import iter_events
from averif.reasons import short_reason
from averif.report import load_scorecard
from averif.store.runs import RunStore, infer_store_root
from averif.store.table import matches_condition, unpack_sims
from averif.store.wave_links import check_dir_name
from averif.units import format_compact

_MAX_EXAMPLES = 8


def explain_check(
    invocation: Path,
    check_id: str,
    *,
    store_path: Path | None = None,
) -> str:
    """Text report: failing conditions, one line per distinct reason, and a sim log."""
    invocation = Path(invocation)
    check_id = check_id.strip()
    if not check_id:
        raise PlanError("averif why needs a check id")
    card = _scorecard_check(invocation, check_id)
    all_rows = _read_results(invocation)
    rows = [row for row in all_rows if str(row.get("check") or "") == check_id]
    if card is None and not rows:
        parquet = invocation / "results.parquet"
        scorecard = invocation / "scorecard.yaml"
        if not parquet.is_file() and not scorecard.is_file():
            raise PlanError(f"{invocation} has no results.parquet")
        raise PlanError(f"no check {check_id} in {invocation.name}")

    bad = [row for row in rows if str(row.get("status") or "") != "ok"]
    status = str((card or {}).get("status") or ("NOT_EVALUATED" if bad else ""))
    if rows:
        n_points = len(rows)
        n_bad = len(bad)
    else:
        n_points = int((card or {}).get("n_points") or 0)
        n_bad = int((card or {}).get("n_bad") or 0)
    display = str((card or {}).get("display_value") or "")
    ident = invocation.name
    if status in ("NOT_EVALUATED",) or (status == "NOT_USABLE" and n_bad):
        header = f"{check_id:6} {status:14} {n_bad}/{n_points}  {ident}"
    elif display and status not in ("NOT_EVALUATED", "NOT_USABLE"):
        header = f"{check_id:6} {status:14} {display}  {ident}"
    else:
        header = f"{check_id:6} {status:14} {ident}".rstrip()

    lines = [header]
    if not bad:
        if status == "NOT_EVALUATED" and card and card.get("reason"):
            lines.append(str(card["reason"]))
            return "\n".join(lines)
        limit = str((card or {}).get("limit") or "")
        if limit:
            lines.append(f"limit  {limit}")
        focus = _focus_row(rows, card)
        if focus is not None and not (card or {}).get("stats"):
            lines.append("worst  " + (_condition_label(focus) or _format_axes((card or {}).get("worst_condition") or {})))
        else:
            worst = (card or {}).get("worst_condition") or {}
            if isinstance(worst, dict) and worst:
                lines.append("worst  " + _format_axes(worst))
        blocked = blocking_requires(card or {})
        if blocked:
            lines.append("requires  " + ", ".join(blocked))
        if rows or (invocation / "results.parquet").is_file():
            unit = "samples" if (card or {}).get("stats") else "conditions"
            lines.append(f"all {n_points} {unit} evaluated")
        else:
            lines.append("no results.parquet")
        if focus is not None:
            store = RunStore(_store_root(invocation, store_path))
            logs = _logs_for_focus(focus, all_rows, store)
            _append_logs(lines, logs, limit=12)
        return "\n".join(lines)

    store = RunStore(_store_root(invocation, store_path))
    events = _failed_events(invocation)
    for reason, group in _group_reasons(bad):
        lines.append("")
        lines.append(f"{len(group)}  {reason}")
        shown = group[:_MAX_EXAMPLES]
        for row in shown:
            label = _condition_label(row)
            lines.append(f"    {label}" if label else "    (no condition axes)")
        extra = len(group) - len(shown)
        if extra > 0:
            lines.append(f"    ... {extra} more")
        logs = [( "", path) for path in _logs_for_group(group, all_rows, store, events, invocation, check_id)]
        _append_logs(lines, logs)
    return "\n".join(lines)


def _append_logs(lines: list[str], logs: list[tuple[str, Path]], *, limit: int = _MAX_EXAMPLES) -> None:
    """Print absolute sim.log paths. A label distinguishes several searches."""
    shown = logs[:limit]
    for label, path in shown:
        prefix = f"{label}  " if label else ""
        lines.append(f"    log  {prefix}{path.resolve()}")
    hidden = len(logs) - len(shown)
    if hidden > 0:
        lines.append(f"    ... {hidden} more logs")


def _group_reasons(rows: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for row in rows:
        reason = short_reason(str(row.get("reason") or "")) or str(row.get("status") or "not_evaluated")
        if reason not in groups:
            groups[reason] = []
            order.append(reason)
        groups[reason].append(row)
    rank = {reason: index for index, reason in enumerate(order)}
    order.sort(key=lambda item: (-len(groups[item]), rank[item]))
    return [(reason, groups[reason]) for reason in order]


def _condition_label(row: dict[str, Any]) -> str:
    parts: list[str] = []
    corner = row.get("cond.corner")
    if not _missing(corner):
        parts.append(f"corner={_show_value(corner)}")
    mc = row.get("cond.mc")
    if not _missing(mc):
        parts.append(f"mc={_show_value(mc)}")
    for key in sorted(name for name in row if str(name).startswith("cond.")):
        if key in ("cond.corner", "cond.mc"):
            continue
        value = row.get(key)
        if _missing(value):
            continue
        parts.append(f"{str(key)[5:]}={_show_value(value)}")
    return "  ".join(parts)


def _format_axes(axes: dict[str, Any]) -> str:
    parts = []
    keys = list(axes)
    if "corner" in keys:
        keys.remove("corner")
        keys.insert(0, "corner")
    for key in keys:
        value = axes[key]
        if _missing(value):
            continue
        parts.append(f"{key}={_show_value(value)}")
    return "  ".join(parts)


def _focus_row(rows: list[dict[str, Any]], card: dict[str, Any] | None) -> dict[str, Any] | None:
    """The condition behind the reported value, so a passing check still has a log."""
    ok = [row for row in rows if str(row.get("status") or "") == "ok" and not _missing(row.get("value"))]
    if card and card.get("stats"):
        return next((row for row in ok if matches_condition(row, card["worst_condition"])), None)
    if not ok:
        return None
    target = (card or {}).get("value")
    if isinstance(target, (int, float)) and not isinstance(target, bool) and not _missing(target):
        return min(ok, key=lambda row: abs(float(row["value"]) - float(target)))
    return min(ok, key=lambda row: float(row["value"]))


def _logs_for_focus(
    row: dict[str, Any],
    all_rows: list[dict[str, Any]],
    store: RunStore,
) -> list[tuple[str, Path]]:
    """Logs for one evaluated condition.

    The check row often has no sim hash: the simulations belong to ``ctx.need``
    rows. One path per need, the last simulation of that search.
    """
    found: list[tuple[str, Path]] = []
    seen: set[Path] = set()

    def add(label: str, sim_hash: str) -> None:
        path = _log_for_hash(store, sim_hash)
        if path is None or path in seen:
            return
        seen.add(path)
        found.append((label, path))

    own = _sim_hashes(row.get("sims"))
    if own:
        for sim_hash in own:
            add("", sim_hash)
        return found
    for other in all_rows:
        if str(other.get("check") or ""):
            continue
        hashes = _sim_hashes(other.get("sims"))
        if not hashes or not _compatible_conditions(row, other):
            continue
        measure = str(other.get("measure") or "")
        extra = _extra_axes(row, other)
        label = f"{measure}  {extra}".strip() if measure else extra
        add(label, hashes[-1])
    return found


def _extra_axes(base: dict[str, Any], other: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in sorted(name for name in other if str(name).startswith("cond.")):
        if key in ("cond.corner", "cond.mc") or not _missing(base.get(key)) or _missing(other.get(key)):
            continue
        parts.append(f"{str(key)[5:]}={_show_value(other.get(key))}")
    return "  ".join(parts)


def _logs_for_group(
    rows: list[dict[str, Any]],
    all_rows: list[dict[str, Any]],
    store: RunStore,
    events: list[dict[str, Any]],
    invocation: Path,
    check_id: str,
) -> list[Path]:
    """Sim logs for this reason group, including a ``ctx.need`` the check called."""
    paths: list[Path] = []

    def add(path: Path | None) -> None:
        if path is not None and path not in paths:
            paths.append(path)

    for row in rows:
        for sim_hash in _hashes_for_row(row, all_rows):
            add(_log_for_hash(store, sim_hash))
    if paths:
        return paths
    for row in rows:
        for event in _matching_events(row, events):
            add(_log_for_hash(store, str(event.get("sim") or "")))
    if paths:
        return paths
    # Last resort for an old run whose result row has no sim hash. Walking the
    # wave tree is expensive, so do it only when the table and the event log
    # did not name the simulation.
    for log, meta in _failed_metas(invocation, check_id):
        if any(_meta_matches(row, meta) for row in rows):
            add(log if log.is_file() else None)
    return paths


def _hashes_for_row(row: dict[str, Any], all_rows: list[dict[str, Any]]) -> list[str]:
    own = _sim_hashes(row.get("sims"))
    if own:
        return own
    found: list[str] = []
    reason = str(row.get("reason") or "")
    for other in all_rows:
        if other is row:
            continue
        hashes = _sim_hashes(other.get("sims"))
        if not hashes or not _compatible_conditions(row, other):
            continue
        if not _dependency_explains(reason, other):
            continue
        for sim_hash in hashes:
            if sim_hash not in found:
                found.append(sim_hash)
    return found


def _dependency_explains(parent_reason: str, other: dict[str, Any]) -> bool:
    """True when `other` is the need whose reason was wrapped onto the check."""
    child = str(other.get("reason") or "")
    measure = str(other.get("measure") or "")
    if not child or not parent_reason:
        return False
    if child == parent_reason:
        return True
    return bool(measure) and parent_reason.startswith(f"{measure} ") and child in parent_reason


def _compatible_conditions(row: dict[str, Any], other: dict[str, Any]) -> bool:
    """Shared condition axes agree. A need may omit axes the check recorded."""
    keys = {str(key) for key in row if str(key).startswith("cond.")}
    keys.update(str(key) for key in other if str(key).startswith("cond."))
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


def _matching_events(row: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    matched = [event for event in events if _event_matches(row, event)]
    corner = "" if _missing(row.get("cond.corner")) else str(row.get("cond.corner"))
    same = [event for event in matched if str(event.get("corner") or "") == corner]
    return same or matched


def _event_matches(row: dict[str, Any], event: dict[str, Any]) -> bool:
    if not _reasons_match(str(row.get("reason") or ""), str(event.get("reason") or "")):
        return False
    event_mc = event.get("mc")
    row_mc = row.get("cond.mc")
    if event_mc is not None and not _missing(row_mc):
        return _as_int(event_mc) == _as_int(row_mc)
    return True


def _reasons_match(left: str, right: str) -> bool:
    a = short_reason(left)
    b = short_reason(right)
    if not a or not b:
        return False
    return a == b or b in a or a in b


def _meta_matches(row: dict[str, Any], meta: dict[str, Any]) -> bool:
    if str(meta.get("status") or "") != "failed":
        return False
    row_corner = "" if _missing(row.get("cond.corner")) else str(row.get("cond.corner"))
    meta_corner = "" if meta.get("corner") is None else str(meta.get("corner"))
    corner_ok = bool(row_corner and meta_corner and row_corner == meta_corner)
    row_mc = _as_int(row.get("cond.mc"))
    meta_mc = _as_int(meta.get("mc")) if meta.get("mc") is not None else None
    mc_ok = row_mc is not None and meta_mc is not None and row_mc == meta_mc
    if row_corner and meta_corner and row_corner != meta_corner:
        return False
    if row_mc is not None and meta_mc is not None and row_mc != meta_mc:
        return False
    return corner_ok or mc_ok


def _log_for_hash(store: RunStore, sim_hash: str) -> Path | None:
    if not sim_hash:
        return None
    record = store.record(sim_hash)
    if record is not None and record.log_path.is_file():
        return record.log_path
    return None


def _failed_events(invocation: Path) -> list[dict[str, Any]]:
    return [
        record
        for record in iter_events(invocation / "events.jsonl")
        if record.get("event") == "failed" and record.get("sim")
    ]


def _failed_metas(invocation: Path, check_id: str) -> list[tuple[Path, dict[str, Any]]]:
    found: list[tuple[Path, dict[str, Any]]] = []
    waves = invocation / "waves"
    roots = [waves / check_dir_name(check_id), waves / "_need"]
    seen: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for meta_path in sorted(root.glob("**/meta.json")):
            if meta_path in seen:
                continue
            seen.add(meta_path)
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict) or data.get("status") != "failed":
                continue
            found.append((meta_path.parent / "sim.log", data))
    return found


def _read_results(invocation: Path) -> list[dict[str, Any]]:
    path = invocation / "results.parquet"
    if not path.is_file():
        return []
    frame = pd.read_parquet(path)
    return frame.to_dict(orient="records")


def _scorecard_check(invocation: Path, check_id: str) -> dict[str, Any] | None:
    if not (invocation / "scorecard.yaml").is_file():
        return None
    try:
        document = load_scorecard(invocation)
    except Exception:
        return None
    for item in document.get("checks") or []:
        if isinstance(item, dict) and str(item.get("id") or "") == check_id:
            return item
    return None


def _store_root(invocation: Path, store_path: Path | None) -> Path:
    return infer_store_root(invocation, store_path) or invocation.parent


def _sim_hashes(value: Any) -> list[str]:
    return unpack_sims(value)


def _missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict, bytes, np.ndarray)):
        return False
    try:
        missing = pd.isna(value)
    except (TypeError, ValueError):
        return False
    if isinstance(missing, bool):
        return missing
    return False


def _as_int(value: Any) -> int | None:
    if _missing(value):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _show_value(value: Any) -> str:
    import numpy as np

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
