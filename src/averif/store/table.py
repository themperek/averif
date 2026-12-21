"""results.parquet writer."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pandas as pd


def matches_condition(row: dict[str, Any], condition: dict[str, Any]) -> bool:
    """Match the exact scorecard condition, ignoring sample IDs and absent axes."""
    return condition == {
        key[5:]: value for key, value in row.items()
        if key.startswith("cond.") and key != "cond.mc" and not pd.isna(value)
    }


def unpack_sims(value: Any) -> list[str]:
    """Normalize a ``results.parquet`` ``sims`` cell (list/ndarray/JSON string) to hashes."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                return [text]
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if item and str(item).strip()]
        return [text]
    try:
        items = list(value)
    except TypeError:
        return []
    hashes: list[str] = []
    for item in items:
        if item is None or (isinstance(item, float) and math.isnan(item)):
            continue
        text = str(item).strip()
        if text:
            hashes.append(text)
    return hashes


def write_results(path: Path, rows: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    """Write one row per evaluated measure point."""
    records = []
    for row in rows:
        record: dict[str, Any] = {
            "invocation": meta["invocation"],
            "design": meta["design"],
            "design_hash": meta["design_hash"],
            "check": row["check"],
            "measure": row["measure"],
            "measure_hash": row["measure_hash"],
            "value": row["value"],
            "unit": row["unit"],
            "status": row["status"],
            "reason": row["reason"],
            "sims": list(row["sims"]),
            "marks": json.dumps(row["marks"]),
            "git_commit": meta["git_commit"],
            "git_dirty": bool(meta["git_dirty"]),
            "created": meta["created"],
            "cond.corner": row["corner"],
            "cond.mc": row["mc"],
        }
        for key, value in row["axes"].items():
            if key in ("mc", "corner"):
                continue
            record[f"cond.{key}"] = value
        records.append(record)
    frame = pd.DataFrame.from_records(records)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path, index=False)
