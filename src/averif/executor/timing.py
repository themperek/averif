"""Invocation timing summary from events.jsonl."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from averif.executor.events import load_events


def summarize_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate wall / node / sim timings from an event stream."""
    wall_s: float | None = None
    started_at = ""
    finished_at = ""
    for record in events:
        kind = record.get("event")
        if kind == "invocation_started":
            started_at = str(record.get("ts") or "")
        elif kind == "invocation_finished":
            finished_at = str(record.get("ts") or "")
            if record.get("duration_s") is not None:
                wall_s = float(record["duration_s"])

    counts = {
        "started": sum(1 for e in events if e.get("event") == "started"),
        "finished": sum(1 for e in events if e.get("event") == "finished"),
        "cached": sum(1 for e in events if e.get("event") == "cached"),
        "failed": sum(1 for e in events if e.get("event") == "failed"),
        "nodes": sum(1 for e in events if e.get("event") == "node_finished"),
    }

    sims = [
        {
            "sim": str(e.get("sim") or "")[:12],
            "analysis": e.get("analysis") or "",
            "corner": e.get("corner") or "",
            "duration_s": float(e.get("duration_s") or 0.0),
            "slot_wait_s": float(e.get("slot_wait_s") or 0.0),
            "license_wait_s": float(e.get("license_wait_s") or 0.0),
            "simulator_s": float(e.get("simulator_s") or 0.0),
            "event": e.get("event"),
        }
        for e in events
        if e.get("event") in {"finished", "failed"} and e.get("duration_s") is not None
    ]
    sims.sort(key=lambda item: item["duration_s"], reverse=True)

    nodes = [
        {
            "check": e.get("check") or "",
            "corner": e.get("corner") or "",
            "mc": e.get("mc"),
            "duration_s": float(e.get("duration_s") or 0.0),
        }
        for e in events
        if e.get("event") == "node_finished" and e.get("duration_s") is not None
    ]
    nodes.sort(key=lambda item: item["duration_s"], reverse=True)

    return {
        "wall_s": wall_s,
        "started_at": started_at,
        "finished_at": finished_at,
        "counts": counts,
        "sims": sims,
        "nodes": nodes,
    }


def render_timing_markdown(summary: dict[str, Any], *, top_n: int = 20) -> str:
    wall = summary.get("wall_s")
    wall_text = f"{wall:.3f} s" if wall is not None else "—"
    counts = summary.get("counts") or {}
    lines = [
        "# Timing",
        "",
        f"- **Wall clock:** {wall_text}",
    ]
    if summary.get("started_at"):
        lines.append(f"- **Started:** `{summary['started_at']}`")
    if summary.get("finished_at"):
        lines.append(f"- **Finished:** `{summary['finished_at']}`")
    license_wait = sum(item.get("license_wait_s", 0) for item in summary.get("sims", []))
    if license_wait:
        lines.append(f"- **Cumulative license check wait:** {license_wait:.3f} s")
    lines.extend(
        [
            (
                f"- **Sims:** started={counts.get('started', 0)} "
                f"finished={counts.get('finished', 0)} "
                f"cached={counts.get('cached', 0)} "
                f"failed={counts.get('failed', 0)}"
            ),
            f"- **Nodes finished:** {counts.get('nodes', 0)}",
            "",
        ]
    )

    sims = list(summary.get("sims") or [])[:top_n]
    lines.extend(
        [
            "## Slowest simulations",
            "",
            "| duration_s | simulator_s | slot_wait_s | analysis | corner | sim | event |",
            "| ---: | ---: | ---: | :--- | :--- | :--- | :--- |",
        ]
    )
    if not sims:
        lines.append("| — | — | — | — | — | — | — |")
    else:
        for item in sims:
            lines.append(
                f"| {item['duration_s']:.3f} | {item['simulator_s']:.3f} | "
                f"{item['slot_wait_s']:.3f} | `{item['analysis']}` | `{item['corner']}` | "
                f"`{item['sim']}` | {item['event']} |"
            )

    nodes = list(summary.get("nodes") or [])[:top_n]
    lines.extend(
        [
            "",
            "## Slowest check nodes",
            "",
            "| duration_s | check | corner | mc |",
            "| ---: | :--- | :--- | ---: |",
        ]
    )
    if not nodes:
        lines.append("| — | — | — | — |")
    else:
        for item in nodes:
            mc = item.get("mc")
            mc_text = "—" if mc is None else str(mc)
            lines.append(
                f"| {item['duration_s']:.3f} | `{item['check']}` | `{item['corner']}` | {mc_text} |"
            )
    lines.append("")
    return "\n".join(lines)


def write_timing_summary(directory: Path, *, top_n: int = 20) -> dict[str, Any]:
    """Read ``events.jsonl`` and write ``timing.md``. Returns the summary dict."""
    directory = Path(directory)
    events = load_events(directory / "events.jsonl")
    summary = summarize_events(events)
    (directory / "timing.md").write_text(
        render_timing_markdown(summary, top_n=top_n),
        encoding="utf-8",
    )
    return summary


def round_s(value: float) -> float:
    return round(float(value), 6)
