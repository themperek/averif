"""Invocation directories, project resolution, and provenance hashing."""

from __future__ import annotations

import hashlib
import inspect
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from averif.errors import PlanError

if TYPE_CHECKING:
    from averif.planner import Plan


def git_provenance(root: Path) -> tuple[str, bool]:
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        dirty = subprocess.call(["git", "diff", "--quiet"], cwd=root, stderr=subprocess.DEVNULL) != 0
        return commit, dirty
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return "", True


def design_hash(plan: Plan) -> str:
    digest = hashlib.sha256()
    files = [
        plan.design.path,
        plan.design.netlist,
        *sorted(plan.design.testbenches.values(), key=lambda item: str(item)),
    ]
    analyses = plan.design.root / "analyses"
    if analyses.is_dir():
        files.extend(sorted(path for path in analyses.iterdir() if path.is_file()))
    for path in files:
        if path.is_file():
            digest.update(str(path.name).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def measure_hash(fn: Callable) -> str:
    source = inspect.getsourcefile(fn)
    if not source:
        return ""
    return hashlib.sha256(Path(source).read_bytes()).hexdigest()[:12]


def new_invocation(store: Path, design: str, kind: str) -> tuple[str, Path]:
    """Create a unique invocation directory.

    The first name in a UTC second is ``<stamp>_<design>_<kind>``. A second
    creator in that second, including another process, gets ``-<pid>-<n>``.
    ``mkdir`` is the uniqueness check: two processes cannot both win the same name.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}_{design}_{kind}"
    root = store / "invocations"
    root.mkdir(parents=True, exist_ok=True)
    pid = os.getpid()
    for attempt in range(10_000):
        name = base if attempt == 0 else f"{base}-{pid}-{attempt}"
        path = root / name
        try:
            path.mkdir(parents=False, exist_ok=False)
        except FileExistsError:
            continue
        return name, path
    raise PlanError(f"could not create an invocation directory under {root}")


def find_project(invocation: Path) -> Path:
    from averif.design import has_design_layout

    candidates = [Path.cwd(), *invocation.resolve().parents]
    for candidate in candidates:
        if has_design_layout(candidate):
            return candidate
    raise PlanError(f"no project.toml above {invocation}")


def resolve_invocation(text: str, *, store: Path | None = None) -> Path:
    """Resolve a path, invocation directory name, or store label to an invocation dir."""
    path = Path(text)
    if path.is_dir():
        return path.resolve()
    candidate = Path.cwd() / text
    if candidate.is_dir():
        return candidate.resolve()

    store_path = Path(store) if store is not None else _guess_store(Path.cwd())
    if store_path is not None:
        from averif.labels import get_label, invocations_dir

        inv = invocations_dir(store_path) / text
        if inv.is_dir():
            return inv.resolve()
        labeled = get_label(store_path, text)
        if labeled is not None:
            return labeled
    raise PlanError(f"invocation not found: {text}")


def _guess_store(start: Path) -> Path | None:
    for candidate in [start, *start.resolve().parents]:
        if (candidate / "project.toml").is_file():
            try:
                from averif.config import load_project_config

                return load_project_config(candidate).store_path
            except Exception:
                return candidate / "store"
    return None
