"""Compare two or more invocation scorecards (labels or paths)."""

from __future__ import annotations

import os
import string
from pathlib import Path
from typing import Any

from averif.errors import PlanError
from averif.filters import format_filter
from averif.report import load_scorecard
from averif.units import format_compact


def compare_scorecards(
    *paths: Path,
    write: bool = True,
) -> tuple[str, int]:
    """Return ``(report_text, exit_code)`` for two or more invocations.

    Exit code is ``1`` when any later invocation introduces a FAIL that the
    first (baseline) did not have; otherwise ``0``. When ``write`` is true,
    write ``compare.md`` under the last invocation.
    """
    if len(paths) < 2:
        raise PlanError("compare needs at least two invocations")

    resolved = [Path(path) for path in paths]
    cards = [load_scorecard(path) for path in resolved]
    labels = [_slot_label(index) for index in range(len(cards))]
    names = [str(card.get("invocation") or path.name) for card, path in zip(cards, resolved)]
    by_id = [{str(item["id"]): item for item in card.get("checks") or []} for card in cards]
    check_ids = sorted(set().union(*(mapping.keys() for mapping in by_id)))
    write_dir = resolved[-1]

    title = " vs ".join(f"`{name}`" for name in names)
    lines = [f"# Compare: {title}", ""]
    for label, name, path in zip(labels, names, resolved):
        link = _scorecard_link(path, write_dir, label=f"{label} `{name}`")
        lines.append(f"- **Scorecard {label}:** {link}")
    for label, card in zip(labels, cards):
        kind = _invocation_kind(card)
        lines.append(
            f"- **{label}:** kind `{kind}`  verdict `{card.get('verdict', '')}`  "
            f"filter `{_filter_text(card)}`  "
            f"design_hash `{_design_hash(card)}`  git `{_git(card)}`"
        )
    lines.append("")
    disjoint = _disjoint_checks(by_id)
    if disjoint:
        lines.append(
            "These invocations do not share a check id. "
            "They are different measurements, so this compare has no value table."
        )
        lines.append("")
    lines.extend(_read_notes(cards, labels, by_id))
    lines.extend(_parameter_section(cards, labels))

    if disjoint:
        report = "\n".join(lines)
        if write:
            dest = write_dir / "compare.md"
            dest.write_text(report, encoding="utf-8")
        return report, 0

    # Check table: per-invocation status / measured / margin (compact for N>=2).
    header_cells = ["ID"]
    align_cells = [":---"]
    for label, card in zip(labels, cards):
        measured_hdr = f"Measured {label}"
        if _is_sweep(card):
            measured_hdr = f"Measured {label} (worst across sweep)"
        header_cells.extend([f"Status {label}", measured_hdr, f"Margin {label}"])
        align_cells.extend([":---", "---:", "---:"])
    if len(cards) == 2:
        header_cells.append("Δ (B−A)")
        align_cells.append("---:")
    lines.append("| " + " | ".join(header_cells) + " |")
    lines.append("| " + " | ".join(align_cells) + " |")

    new_fails = 0
    baseline = by_id[0]
    for check_id in check_ids:
        row_cells = [f"**{check_id}**"]
        values: list[Any] = []
        unit = ""
        for mapping, card in zip(by_id, cards):
            item = mapping.get(check_id, {})
            status = str(item.get("status") or "—")
            measured = item.get("display_value") or "—"
            worst = _format_condition_short(item.get("worst_condition") or {})
            if worst and measured != "—":
                measured = f"{measured} @ {worst}"
            margin = _margin_text(item.get("margin_pct"))
            row_cells.extend([status, str(measured), margin])
            values.append(item.get("value"))
            unit = str(item.get("unit") or unit)
        status_0 = str(baseline.get(check_id, {}).get("status") or "—")
        for mapping in by_id[1:]:
            status = str(mapping.get(check_id, {}).get("status") or "—")
            if status == "FAIL" and status_0 != "FAIL":
                new_fails += 1
                break
        if len(cards) == 2:
            row_cells.append(_delta_text(values[0], values[1], unit))
        lines.append("| " + " | ".join(row_cells) + " |")

    lines.append("")
    if new_fails:
        lines.append(
            f"**Regressions:** {new_fails} check(s) newly FAIL vs baseline {labels[0]}."
        )
    else:
        lines.append(f"**Regressions:** none (no new FAIL vs {labels[0]}).")
    lines.append("")
    report = "\n".join(lines)

    if write:
        dest = write_dir / "compare.md"
        dest.write_text(report, encoding="utf-8")

    return report, (1 if new_fails else 0)


def _slot_label(index: int) -> str:
    if index < 26:
        return string.ascii_uppercase[index]
    return f"R{index + 1}"


def _scorecard_link(target: Path, from_dir: Path, *, label: str) -> str:
    """Markdown link to ``scorecard.md``, relative to ``from_dir`` when possible."""
    scorecard = Path(target) / "scorecard.md"
    if not scorecard.is_file():
        return f"{label} *(scorecard.md missing)*"
    try:
        href = Path(os.path.relpath(scorecard.resolve(), Path(from_dir).resolve())).as_posix()
    except Exception:
        href = scorecard.resolve().as_posix()
    return f"[{label}]({href})"


def _filter_text(card: dict[str, Any]) -> str:
    return format_filter(_filter_dict(card), empty="—")


def _parameters(card: dict[str, Any]) -> dict[str, Any]:
    design = card.get("design") or {}
    raw = design.get("parameters") or {}
    return {str(key): value for key, value in raw.items()} if isinstance(raw, dict) else {}


def _param_text(value: Any) -> str:
    try:
        return format_compact(float(value))
    except (TypeError, ValueError):
        return str(value) if value is not None else "—"


def _params_equal(a: Any, b: Any) -> bool:
    try:
        if a is None or b is None:
            return a is None and b is None
        return abs(float(a) - float(b)) <= 1e-12 * max(1.0, abs(float(a)), abs(float(b)))
    except (TypeError, ValueError):
        return a == b


def _filter_dict(card: dict[str, Any]) -> dict[str, Any]:
    prov = card.get("provenance") or {}
    filt = prov.get("filter") or {}
    return filt if isinstance(filt, dict) else {}


def _is_sweep(card: dict[str, Any]) -> bool:
    filt = _filter_dict(card)
    return bool(filt.get("vary") or card.get("sensitivity"))


def _invocation_kind(card: dict[str, Any]) -> str:
    if _is_sweep(card):
        vary = _filter_dict(card).get("vary") or []
        if isinstance(vary, list) and vary:
            return "sweep (" + ", ".join(str(item) for item in vary) + ")"
        return "sweep"
    return "run"


def _read_notes(
    cards: list[dict[str, Any]],
    labels: list[str],
    by_id: list[dict[str, dict[str, Any]]],
) -> list[str]:
    notes = []
    for label, card in zip(labels, cards):
        if not _is_sweep(card):
            continue
        vary = _filter_dict(card).get("vary") or []
        vary_text = ", ".join(str(item) for item in vary) if isinstance(vary, list) else str(vary)
        notes.append(
            f"- **{label}** is a **sweep** (`{vary_text or 'vary'}`). "
            "Overview measured/margin values are the **worst point across that grid**, "
            f"not the base `design` parameters alone. Open {label}'s scorecard "
            "**Sensitivity** table for per-point results."
        )
    notes.extend(_corner_shift_notes(by_id, labels))
    if not notes:
        return []
    return ["## How to read", "", *notes, ""]


def _disjoint_checks(by_id: list[dict[str, dict[str, Any]]]) -> bool:
    """True when no check id appears on more than one scorecard."""
    if not any(by_id):
        return False
    seen: dict[str, int] = {}
    for mapping in by_id:
        for check_id in mapping:
            seen[check_id] = seen.get(check_id, 0) + 1
    return all(count < 2 for count in seen.values())


def _corner_shift_notes(
    by_id: list[dict[str, dict[str, Any]]],
    labels: list[str],
) -> list[str]:
    """Call out a Δ that subtracts two different worst corners."""
    if len(by_id) != 2:
        return []
    notes = []
    shared = sorted(set(by_id[0]) & set(by_id[1]))
    for check_id in shared:
        left = (by_id[0][check_id].get("worst_condition") or {}).get("corner")
        right = (by_id[1][check_id].get("worst_condition") or {}).get("corner")
        if left and right and str(left) != str(right):
            notes.append(
                f"- **{check_id}** Δ is worst minus worst: "
                f"`{left}` on {labels[0]}, `{right}` on {labels[1]}."
            )
    return notes


def _format_condition_short(condition: dict[str, Any]) -> str:
    if not condition:
        return ""
    keys = ["corner"] if "corner" in condition else []
    keys.extend(key for key in condition if key not in {"corner", "mc"})
    parts = []
    for key in keys:
        value = condition[key]
        if isinstance(value, float):
            parts.append(f"{key}={format_compact(value)}")
        else:
            parts.append(f"{key}={value}")
    return ", ".join(parts)


def _parameter_section(cards: list[dict[str, Any]], labels: list[str]) -> list[str]:
    """Show base-parameter diffs and any sweep vary axes."""
    params_list = [_parameters(card) for card in cards]
    keys = sorted(set().union(*(params.keys() for params in params_list)))
    diffs: list[str] = []
    for key in keys:
        values = [params.get(key) for params in params_list]
        present = [key in params for params in params_list]
        if not all(present) or not all(_params_equal(values[0], value) for value in values[1:]):
            diffs.append(key)

    vary_rows = []
    for label, card in zip(labels, cards):
        vary = _filter_dict(card).get("vary")
        if vary:
            vary_rows.append((label, vary))

    lines = ["## Parameters", ""]
    if not keys and not vary_rows:
        lines.append("*(no parameters recorded on these scorecards)*")
        lines.append("")
        return lines

    if vary_rows:
        lines.append(
            "Sweep axes (these make overview metrics differ even when base params match):"
        )
        lines.append("")
        for label, vary in vary_rows:
            text = ", ".join(str(item) for item in vary) if isinstance(vary, list) else str(vary)
            lines.append(f"- **{label} vary:** `{text}`")
        lines.append("")

    if not diffs:
        if vary_rows:
            lines.append(
                "**Base parameters:** identical across invocations "
                "(differences come from the sweep axes above)."
            )
        else:
            lines.append("**Parameters:** identical")
        lines.append("")
        return lines

    header = "| Parameter | " + " | ".join(labels) + " |"
    align = "| :--- | " + " | ".join(["---:"] * len(labels)) + " |"
    lines.extend(["Differing **base** parameters:", "", header, align])
    for key in diffs:
        cells = [f"`{key}`"]
        for params in params_list:
            cells.append(_param_text(params[key]) if key in params else "—")
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    return lines


def _design_hash(card: dict[str, Any]) -> str:
    design = card.get("design") or {}
    return str(design.get("design_hash") or "")


def _git(card: dict[str, Any]) -> str:
    prov = card.get("provenance") or {}
    commit = prov.get("git_commit") or ""
    dirty = " dirty" if prov.get("git_dirty") else ""
    return f"{commit}{dirty}" if commit else "—"


def _margin_text(margin: Any) -> str:
    if margin is None:
        return "—"
    try:
        return f"{float(margin):+.1f}%"
    except (TypeError, ValueError):
        return "—"


def _delta_text(value_a: Any, value_b: Any, unit: str) -> str:
    try:
        if value_a is None or value_b is None:
            return "—"
        delta = float(value_b) - float(value_a)
    except (TypeError, ValueError):
        return "—"
    shown = format_compact(delta)
    return f"{shown} {unit}".strip() if unit else shown
