"""Deterministic scorecard.yaml and scorecard.md."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from averif.checks import blocking_requires, sort_for_report
from averif.filters import format_filter
from averif.reasons import short_reason
from averif.units import format_compact, format_display


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if hasattr(value, "item") and callable(value.item):
        try:
            return value.item()
        except Exception:
            return value
    return value


def build_scorecard(
    *,
    invocation: str,
    project: str,
    design_name: str,
    design_hash: str,
    parameters: dict[str, float],
    summarized: list[dict[str, Any]],
    verdict: str,
    engine: str,
    git_commit: str,
    git_dirty: bool,
    n_simulated: int,
    wall_s: float | None = None,
    started_at: str = "",
    finished_at: str = "",
    filter_info: dict[str, Any] | None = None,
    sensitivity: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    counts = {
        "total": len(summarized),
        "proposed": sum(item.get("requirement_status") == "proposed" for item in summarized),
        "passed": sum(item["status"] == "PASS" for item in summarized),
        "failed": sum(item["status"] == "FAIL" for item in summarized),
        "not_evaluated": sum(item["status"] == "NOT_EVALUATED" for item in summarized),
        "not_usable": sum(item["status"] == "NOT_USABLE" for item in summarized),
        "info": sum(item["status"] == "INFO" for item in summarized),
    }
    provenance: dict[str, Any] = {
        "engine": engine,
        "git_commit": git_commit,
        "git_dirty": git_dirty,
        "n_simulated": int(n_simulated),
    }
    if wall_s is not None:
        provenance["wall_s"] = float(wall_s)
    if started_at:
        provenance["started_at"] = started_at
    if finished_at:
        provenance["finished_at"] = finished_at
    if filter_info:
        provenance["filter"] = _plain(filter_info)
    if engine == "fake":
        provenance["synthetic"] = True
        provenance["note"] = "Analytic stand-in. Not a circuit result."
    document: dict[str, Any] = {
        "schema_version": 1,
        "invocation": invocation,
        "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "project": project,
        "design": {
            "name": design_name,
            "design_hash": design_hash,
            "parameters": {key: float(value) for key, value in parameters.items()},
        },
        "provenance": provenance,
        "verdict": verdict,
        "counts": counts,
        "checks": [_plain(item) for item in summarized],
    }
    if sensitivity:
        document["sensitivity"] = [_plain(item) for item in sensitivity]
    return document


def write_scorecard(directory: Path, document: dict[str, Any]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    yaml_text = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    (directory / "scorecard.yaml").write_text(yaml_text, encoding="utf-8")
    (directory / "scorecard.md").write_text(render_markdown(document), encoding="utf-8")


def attach_figures(document: dict[str, Any], artifacts: list[dict[str, Any]]) -> dict[str, Any]:
    """Store rendered figure/analytic artifacts on the scorecard document."""
    document = dict(document)
    document["figures"] = [_plain(item) for item in artifacts]
    return document


def attach_schematic(document: dict[str, Any], artifact: dict[str, Any] | None) -> dict[str, Any]:
    """Store an optional schematic artifact (e.g. one RNL SVG) on the scorecard."""
    return attach_schematics(document, [] if artifact is None else [artifact])


def attach_schematics(document: dict[str, Any], artifacts: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Store drawable schematic sheets on the scorecard."""
    document = dict(document)
    sheets = [_plain(item) for item in (artifacts or []) if item]
    if not sheets:
        document.pop("schematic", None)
        document.pop("schematics", None)
        return document
    document["schematics"] = sheets
    document["schematic"] = sheets[0]
    return document


def load_scorecard(directory: Path) -> dict[str, Any]:
    path = directory / "scorecard.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a mapping")
    return data


def scorecard_engine(document: dict[str, Any]) -> str:
    """Return the simulator engine recorded on a scorecard document."""
    provenance = document.get("provenance")
    if isinstance(provenance, dict) and provenance.get("engine"):
        return str(provenance["engine"])
    if document.get("engine"):
        return str(document["engine"])
    return "fake"


def render_markdown(document: dict[str, Any]) -> str:
    design = document["design"]["name"]
    verdict = document["verdict"]
    counts = document["counts"]
    proposed = counts.get("proposed", 0)
    proposed_note = f" (of which {proposed} proposed)" if proposed else ""
    provenance = document.get("provenance") or {}
    shown = verdict
    if provenance.get("synthetic") or provenance.get("engine") == "fake":
        shown = f"{verdict} (fake engine, synthetic data)"
    lines = [
        f"# Scorecard: {design} — **{shown}**",
        "",
        f"- **Invocation:** `{document['invocation']}`",
        f"- **Engine:** `{provenance.get('engine', '')}`",
        f"- **Simulations this invocation:** {provenance.get('n_simulated', 0)}",
    ]
    if provenance.get("note"):
        lines.append(f"- **Note:** {provenance['note']}")
    if provenance.get("wall_s") is not None:
        lines.append(f"- **Wall clock:** {float(provenance['wall_s']):.3f} s")
    filt = provenance.get("filter") or {}
    if filt:
        lines.append(f"- **Filter:** `{format_filter(filt)}`")
    lines.extend(
        [
            (
                f"- **Summary:** {counts.get('passed', 0)} PASS, {counts.get('failed', 0)} FAIL, "
                f"{counts.get('not_evaluated', 0)} NOT EVALUATED, {counts.get('not_usable', 0)} NOT USABLE, "
                f"{counts.get('info', 0)} INFO{proposed_note}"
            ),
            "",
        ]
    )
    sheets = _schematic_sheets(document)
    if sheets:
        title = "Schematic" if len(sheets) == 1 else "Schematics"
        lines.extend([f"## {title}", ""])
        for item in sheets:
            caption = item.get("caption") or "Schematic"
            path = item.get("path") or ""
            if len(sheets) > 1:
                lines.extend([f"### {caption}", ""])
            lines.extend([f"![{caption}]({path})", ""])
    lines.extend(
        [
            "## Simulation Parameters",
            "",
            "| Parameter | Value |",
            "| :--- | ---: |",
        ]
    )
    for name, value in document["design"]["parameters"].items():
        lines.append(f"| `{name}` | {format_compact(float(value))} |")
    sensitivity = document.get("sensitivity") or []
    if sensitivity:
        lines.extend(
            [
                "",
                "Overview measured values below are the **worst point across the "
                "Sensitivity** grid — see that table for per-point results.",
                "",
            ]
        )
        lines.extend(_render_sensitivity(sensitivity))
    lines.extend(["", "## Overview", ""])
    lines.append(
        "The number is the worst point against the limit, or the extreme for an informative check."
    )
    lines.append("")
    ordered = sort_for_report(list(document["checks"]))
    limited = [item for item in ordered if not item.get("informative")]
    informative = [item for item in ordered if item.get("informative")]
    if limited:
        if informative:
            lines.extend(["### Limited", ""])
        lines.extend(_overview_table(limited, value_header="Worst"))
    if informative:
        if limited:
            lines.extend(["", "### Informative", ""])
        lines.extend(_overview_table(informative, value_header="Extreme"))
    if not limited and not informative:
        lines.extend(_overview_table([], value_header="Worst"))
    failing = [item for item in ordered if item["status"] in ("FAIL", "NOT_EVALUATED", "NOT_USABLE")]
    if failing:
        lines.extend(["", "## Failing & Attention Items", ""])
        for item in failing:
            reason = short_reason(str(item.get("reason") or ""))
            if item["status"] == "NOT_USABLE" and not reason:
                blocked = blocking_requires(item)
                if blocked:
                    reason = "requires " + ", ".join(blocked)
            count = ""
            if item["status"] == "NOT_EVALUATED" and item.get("n_points"):
                count = f" ({item.get('n_bad', 0)}/{item['n_points']})"
            extra = f" — {reason}" if reason else ""
            lines.append(f"- **{item['id']}** {item['status']}{count}: {_requirement_text(item)}{extra}")
    figures = document.get("figures") or []
    if figures:
        lines.extend(["", "## Figures", ""])
        for item in figures:
            check_id = item.get("check") or ""
            if item.get("kind") == "figure":
                caption = item.get("caption") or check_id
                path = item.get("path") or ""
                lines.append(f"### {check_id}: {caption}")
                lines.append("")
                lines.append(f"![{caption}]({path})")
                lines.append("")
            elif item.get("kind") == "analytic":
                title = item.get("title") or check_id
                lines.append(f"### {check_id}: {title}")
                lines.append("")
                lines.append(str(item.get("markdown") or ""))
                lines.append("")
    lines.append("")
    return "\n".join(lines)


def _requirement_text(item: dict[str, Any]) -> str:
    prefix = "**(proposed)** " if item.get("requirement_status") == "proposed" else ""
    return f"{prefix}{item['text']}"


def _overview_table(items: list[dict[str, Any]], *, value_header: str) -> list[str]:
    lines = [
        f"| Status | ID | Requirement | Simulator | {value_header} | Limit | Margin | Worst Condition |",
        "| :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- |",
    ]
    for item in items:
        margin = item.get("margin_pct")
        margin_text = "—" if margin is None else f"`{margin:+.1f}%`"
        measured = item.get("display_value") or "—"
        limit_text = f"`{item['limit']}`" if item.get("limit") else "—"
        worst = _format_condition(item.get("worst_condition") or {})
        lines.append(
            f"| **{item['status']}** | **{item['id']}** | {_requirement_text(item)} | `{item.get('simulator', '')}` | "
            f"**{measured}** | {limit_text} | {margin_text} | {worst} |"
        )
    return lines


def _schematic_sheets(document: dict[str, Any]) -> list[dict[str, Any]]:
    sheets = [item for item in (document.get("schematics") or []) if isinstance(item, dict) and item.get("path")]
    if sheets:
        return sheets
    one = document.get("schematic") or {}
    if isinstance(one, dict) and one.get("path"):
        return [one]
    return []


def _render_sensitivity(rows: list[dict[str, Any]]) -> list[str]:
    vary_keys: list[str] = []
    for row in rows:
        for key in (row.get("vary") or {}):
            if key not in vary_keys:
                vary_keys.append(str(key))
    check_ids: list[str] = []
    for row in rows:
        for check_id in (row.get("checks") or {}):
            if check_id not in check_ids:
                check_ids.append(str(check_id))
    head = "| " + " | ".join([*(f"`{k}`" for k in vary_keys), *check_ids]) + " |"
    align = "| " + " | ".join([":---"] * len(vary_keys) + ["---:"] * len(check_ids)) + " |"
    lines = ["## Sensitivity", "", head, align]
    for row in rows:
        vary = row.get("vary") or {}
        checks = row.get("checks") or {}
        cells = []
        for key in vary_keys:
            value = vary.get(key)
            if isinstance(value, float):
                cells.append(format_compact(value))
            elif value is None:
                cells.append("—")
            else:
                cells.append(str(value))
        for cid in check_ids:
            cell = checks.get(cid) or {}
            status = cell.get("status") or "—"
            measured = cell.get("display_value") or ""
            if measured:
                cells.append(f"{status} {measured}")
            else:
                cells.append(str(status))
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    return lines


def _format_condition(condition: dict[str, Any]) -> str:
    if not condition:
        return "—"
    parts = []
    for key, value in condition.items():
        if isinstance(value, float):
            shown = format_compact(value)
        else:
            shown = str(value)
        parts.append(f"`{key}={shown}`")
    return ", ".join(parts)
