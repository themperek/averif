"""Aggregate per-point rows into check statuses, margins, and a verdict."""

from __future__ import annotations

from typing import Any

import numpy as np

from averif.reasons import short_reason
from averif.spec import Check, MonteCarlo
from averif.units import format_display

_STATUS_RANK = {"FAIL": 0, "NOT_EVALUATED": 1, "NOT_USABLE": 2, "PASS": 3, "INFO": 4}


def aggregate_checks(checks: list[Check], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return one scorecard record per check, in declaration order."""
    summarized = [_summarize(check, rows) for check in checks]
    by_id = {item["id"]: item for item in summarized}
    for check, item in zip(checks, summarized):
        required = [_require_id(ref) for ref in check.requires]
        item["requires"] = []
        blocked = False
        for req_id in required:
            status = by_id.get(req_id, {}).get("status", "NOT_EVALUATED")
            item["requires"].append({"id": req_id, "status": status})
            if status != "PASS":
                blocked = True
        if item["status"] == "NOT_EVALUATED":
            continue
        if blocked:
            item["status"] = "NOT_USABLE"
    return summarized


def verdict_of(checks: list[Check], summarized: list[dict[str, Any]]) -> str:
    informative = {check.id for check in checks if check.informative}
    relevant = [item for item in summarized if item["id"] not in informative]
    if not relevant and summarized:
        return "INFO"
    if any(item["status"] == "FAIL" for item in relevant):
        return "FAIL"
    if any(item["status"] in ("NOT_EVALUATED", "NOT_USABLE") for item in relevant):
        return "INCOMPLETE"
    return "PASS"


def exit_code(verdict: str) -> int:
    return {"PASS": 0, "INFO": 0, "FAIL": 1, "INCOMPLETE": 2}.get(verdict, 3)


def _dominant_reason(rows: list[dict[str, Any]]) -> str:
    """Most common short reason. Ties keep the earliest one."""
    counts: dict[str, int] = {}
    order: list[str] = []
    for row in rows:
        text = short_reason(str(row.get("reason") or ""))
        if not text:
            continue
        if text not in counts:
            order.append(text)
            counts[text] = 0
        counts[text] += 1
    if not order:
        return ""
    return max(order, key=lambda item: (counts[item], -order.index(item)))


def _require_id(ref: Any) -> str:
    if isinstance(ref, str):
        return ref
    return str(ref.id)


def format_check_line(item: dict[str, Any]) -> str:
    """One terminal line: ``C1 NOT_EVALUATED 17/120 spectre: ERROR ...``."""
    status = str(item.get("status") or "")
    check_id = str(item.get("id") or "")
    measured = str(item.get("display_value") or "")
    reason = short_reason(str(item.get("reason") or ""))
    if status == "NOT_USABLE" and not reason:
        blocked = blocking_requires(item)
        if blocked:
            reason = "requires " + ", ".join(blocked)
    if status in ("NOT_EVALUATED", "NOT_USABLE") or not measured:
        n_points = int(item.get("n_points") or 0)
        n_bad = int(item.get("n_bad") or 0)
        if status == "NOT_USABLE" and n_bad == 0:
            detail = reason
        else:
            detail = f"{n_bad}/{n_points}" if n_points else ""
            if reason:
                detail = f"{detail}  {reason}".strip()
        return f"{check_id:6} {status:14} {detail}".rstrip()
    limit = str(item.get("limit") or "")
    margin = item.get("margin_pct")
    if limit:
        margin_text = f"  ({margin:+.1f}%)" if isinstance(margin, (int, float)) else ""
        return f"{check_id:6} {status:14} {measured:12}  {limit}{margin_text}"
    return f"{check_id:6} {status:14} {measured}"


def blocking_requires(item: dict[str, Any]) -> list[str]:
    """Check ids in ``requires`` that did not PASS."""
    blocked: list[str] = []
    for req in item.get("requires") or []:
        if isinstance(req, dict) and req.get("status") != "PASS" and req.get("id"):
            blocked.append(str(req["id"]))
        elif isinstance(req, str):
            blocked.append(req)
    return blocked


def _summarize(check: Check, rows: list[dict[str, Any]]) -> dict[str, Any]:
    own = [row for row in rows if row["check"] == check.id]
    bad = [row for row in own if row.get("status") != "ok"]
    unit = getattr(check.measure, "unit", "")
    base = {
        "id": check.id,
        "text": check.text,
        "requirement_status": check.status,
        "measure": check.measure_name,
        "simulator": own[0]["simulator"] if own else "",
        "unit": unit,
        "informative": check.informative,
        "requires": [],
        "n_points": len(own),
        "n_bad": len(bad),
    }
    reason = _dominant_reason(bad)
    groups = []
    if check.mc is not None and own and not bad:
        try:
            groups = _mc_groups(own, check.mc)
        except ValueError as exc:
            reason = str(exc)
    if not own or bad or reason:
        base.update(
            status="NOT_EVALUATED",
            value=None,
            display_value="",
            limit=check.limit.display() if check.limit else "",
            margin_pct=None,
            worst_condition={},
            reason=reason,
        )
        return base
    mode = check.worst or (check.limit.inferred_worst() if check.limit else "maxabs")
    if check.mc is not None:
        # A display preference must never hide a failing condition.
        values = [group[0] for group in groups]
        if check.limit is not None:
            mode = "all"
        value, worst, stats, samples = groups[_worst_index(values, mode, check)]
        # Bootstrap only the reported distribution.
        if check.mc.ci and len(samples) > 1:
            stats["ci_95"] = list(_std_ci(samples))
        base["stats"] = stats
    else:
        values = [float(row["value"]) for row in own]
        index = _worst_index(values, mode, check)
        value = values[index]
        worst = {"corner": own[index]["corner"]}
        for key, axis_value in own[index]["axes"].items():
            if key == "mc":
                continue
            worst[key] = axis_value
    # Informative checks without a limit report a value, not a verdict.
    status = "INFO"
    margin = None
    if check.limit is not None:
        if mode == "all":
            status = "PASS" if all(check.limit.passes(item) for item in values) else "FAIL"
        else:
            status = "PASS" if check.limit.passes(value) else "FAIL"
        # A relative margin against a zero limit (for example `> 0 s`) is meaningless.
        if check.limit.value != 0 or check.limit.op == "in_range":
            margin = round(check.limit.margin_pct(value), 1)
    base.update(
        status=status,
        value=value,
        display_value=format_display(value, unit),
        limit=check.limit.display() if check.limit else "",
        margin_pct=margin,
        worst_condition=worst,
        reason="",
    )
    return base


def _worst_index(values: list[float], mode: str, check: Check) -> int:
    array = np.asarray(values, dtype=float)
    if mode == "min":
        return int(np.argmin(array))
    if mode == "max":
        return int(np.argmax(array))
    if mode == "all" and check.limit is not None:
        margins = [check.limit.margin_pct(value) for value in values]
        return int(np.argmin(np.asarray(margins)))
    return int(np.argmax(np.abs(array)))


def _mc_groups(rows: list[dict[str, Any]], mc: MonteCarlo):
    """Require exactly one finite draw per planned sample in each condition."""
    groups: dict[tuple, dict[int, float]] = {}
    for row in rows:
        axes = row["axes"]
        key = (row["corner"], tuple(sorted((k, v) for k, v in axes.items() if k != "mc")))
        draws = groups.setdefault(key, {})
        sample = row.get("mc", axes.get("mc"))
        if sample not in range(1, mc.samples + 1) or sample in draws or axes.get("mc", sample) != sample:
            raise ValueError(f"Invalid or duplicate Monte Carlo sample {sample} at {key}")
        if row["value"] is None or not np.isfinite(float(row["value"])):
            raise ValueError(f"Non-finite Monte Carlo sample {sample} at {key}")
        draws[sample] = float(row["value"])

    results = []
    for (corner, axes), draws in groups.items():
        condition = {"corner": corner, **dict(axes)}
        if len(draws) != mc.samples:
            raise ValueError(f"Expected {mc.samples} Monte Carlo samples, got {len(draws)} at {condition}")
        if len(draws) < 2 and mc.stat in ("std", "mean+3std"):
            raise ValueError("Monte Carlo sample standard deviation requires at least two draws")
        samples = np.array([draws[i] for i in range(1, mc.samples + 1)])
        value, stats = _monte_carlo(samples, mc.stat)
        if not np.isfinite(value):
            raise ValueError(f"Non-finite Monte Carlo statistic at {condition}")
        results.append((value, condition, stats, samples))
    return results


def _monte_carlo(array: np.ndarray, stat: str) -> tuple[float, dict[str, Any]]:
    mean = float(np.mean(array))
    std = float(np.std(array, ddof=1)) if len(array) > 1 else 0.0
    if stat == "mean":
        value = mean
    elif stat == "max":
        value = float(np.max(array))
    elif stat == "min":
        value = float(np.min(array))
    elif stat == "mean+3std":
        value = mean + 3.0 * std
    else:
        value = std
    stats: dict[str, Any] = {"samples": int(len(array)), "mean": mean, "std": std}
    return value, stats


def _std_ci(array: np.ndarray) -> tuple[float, float]:
    rng = np.random.default_rng(0)
    boots = np.empty(1000)
    size = len(array)
    for index in range(1000):
        sample = rng.choice(array, size=size, replace=True)
        boots[index] = np.std(sample, ddof=1)
    low, high = np.quantile(boots, [0.025, 0.975])
    return float(low), float(high)


def sort_for_report(summarized: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def key(item: dict[str, Any]) -> tuple:
        margin = item["margin_pct"]
        margin_key = margin if isinstance(margin, (int, float)) else 0.0
        return (_STATUS_RANK.get(item["status"], 9), margin_key, item["id"])

    return sorted(summarized, key=key)
