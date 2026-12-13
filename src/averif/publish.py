"""Copy scorecard artifacts into a git-tracked reports/ directory."""

from __future__ import annotations

import shutil
from pathlib import Path

from averif.errors import PlanError


def publish_invocation(invocation: Path, reports_root: Path, *, name: str | None = None) -> Path:
    """Copy `scorecard.md` (+ `assets/` if present) under ``reports_root/<name>/``."""
    invocation = Path(invocation).resolve()
    scorecard = invocation / "scorecard.md"
    if not scorecard.is_file():
        raise PlanError(f"{invocation} has no scorecard.md (run/report first)")
    dest_name = name or invocation.name
    dest = Path(reports_root) / dest_name
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(scorecard, dest / "scorecard.md")
    yaml_src = invocation / "scorecard.yaml"
    if yaml_src.is_file():
        shutil.copy2(yaml_src, dest / "scorecard.yaml")
    assets = invocation / "assets"
    if assets.is_dir():
        dest_assets = dest / "assets"
        if dest_assets.exists():
            shutil.rmtree(dest_assets)
        shutil.copytree(assets, dest_assets)
    return dest
