"""Shared helpers for simulator adapters (deck tokens, signal lookup, wave I/O)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from averif.executor.local import run_subprocess
from averif.measure import Wave
from averif.sim.base import Rendered, SimRequest
from averif.units import format_compact


def substitution_values(request: SimRequest, temperature: float | None) -> dict[str, str]:
    """Build `{name}` substitution mapping from request parameters and resolved roles."""
    values = {name: format_compact(float(value)) for name, value in request.params.items()}
    # Only when the user supplied a temperature; a deck referencing
    # {temperature} without one fails as unresolved instead of silently
    # receiving an invented 27.
    if temperature is not None:
        values.setdefault("temperature", format_compact(float(temperature)))
    for token, net in request.resolved.items():
        values[token] = net
        if token.startswith("role:"):
            values[token.split(":", 1)[1]] = net
        if ":" not in token:
            values.setdefault(token, net)
    return values


def lookup_signal(arrays: dict[str, Any], aliases: Iterable[str]) -> Any:
    """Exact then case-insensitive lookup across candidate signal aliases."""
    alias_list = list(aliases)
    for alias in alias_list:
        if alias in arrays:
            return arrays[alias]
    lower = {key.lower(): key for key in arrays}
    for alias in alias_list:
        key = lower.get(alias.lower())
        if key is not None:
            return arrays[key]
    return None


def broadcast_wave(
    x: Any,
    y: Any,
    phase: Any = None,
    *,
    source: str = "",
    signal: str = "",
    collapse_scalar_x: bool = False,
) -> Wave:
    """Normalize `(x, y, phase)` arrays to float `Wave`, handling single-point OP broadcasts."""
    x_arr = np.asarray(x, dtype=float)
    y_arr = np.asarray(y, dtype=float)
    if len(y_arr) == 1 and len(x_arr) != 1:
        y_arr = np.full(len(x_arr), float(y_arr[0]), dtype=float)
    if len(x_arr) != len(y_arr):
        if len(y_arr) == 1:
            x_arr = np.asarray([0.0], dtype=float)
        elif collapse_scalar_x and len(x_arr) == 1:
            x_arr = np.asarray([0.0], dtype=float)
            y_arr = np.asarray([float(y_arr[0])], dtype=float)
        else:
            raise ValueError(f"{source}: x/y length mismatch for {signal!r}")
    phase_arr = None if phase is None else np.asarray(phase, dtype=float)
    return Wave(x_arr, y_arr, phase_arr)


def prepare_work_dir(rendered: Rendered, work_dir: Path) -> tuple[Path, Path]:
    """Create `work_dir`, write the rendered deck and any auxiliary files, and recreate `raw/`."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    deck_path = work_dir / rendered.filename
    deck_path.write_text(rendered.text, encoding="utf-8")
    for rel_name, content in rendered.extra_files.items():
        aux_path = work_dir / rel_name
        aux_path.parent.mkdir(parents=True, exist_ok=True)
        aux_path.write_text(content, encoding="utf-8")
    raw_dir = work_dir / "raw"
    if raw_dir.exists():
        shutil.rmtree(raw_dir)
    raw_dir.mkdir(parents=True)
    return deck_path, raw_dir


def merge_sim_log(work_dir: Path, stdout: str, stderr: str) -> str:
    """Combine subprocess stdout/stderr with `work_dir/sim.log` when present."""
    parts = [stdout or "", stderr or ""]
    log_file = Path(work_dir) / "sim.log"
    if log_file.is_file():
        parts.append(log_file.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(part for part in parts if part)


def load_setup_env(
    setup: str | Path | None,
    *,
    base_dir: Path | None = None,
    base_env: dict[str, str] | None = None,
    timeout_s: float = 30.0,
) -> dict[str, str]:
    """Return a subprocess environment after optionally sourcing ``[simulator].setup``.

    ``setup`` may be a path to a shell script (resolved relative to ``base_dir``
    when relative) or an inline shell snippet (for example ``export VAR=1``).
    """
    env0 = dict(base_env) if base_env is not None else os.environ.copy()
    text = str(setup or "").strip()
    if not text:
        return env0

    candidate = Path(text).expanduser()
    if not candidate.is_absolute() and base_dir is not None:
        candidate = (Path(base_dir) / candidate).resolve()

    if candidate.is_file():
        cmd = ["bash", "-c", 'source "$1" >/dev/null && env -0', "_", str(candidate)]
    elif any(ch in text for ch in (" ", "\t", ";", "&", "|", "=")):
        cmd = ["bash", "-c", f"{text} >/dev/null && env -0"]
    else:
        raise RuntimeError(f"simulator setup script not found: {candidate}")

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(base_dir) if base_dir is not None else None,
            capture_output=True,
            text=True,
            env=env0,
            timeout=timeout_s,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"simulator setup failed: {exc}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(
            f"simulator setup failed (exit {proc.returncode})"
            + (f": {detail}" if detail else "")
        )

    parsed: dict[str, str] = {}
    for entry in proc.stdout.split("\0"):
        if "=" not in entry:
            continue
        key, value = entry.split("=", 1)
        parsed[key] = value
    return parsed


def find_binary(binary: str, env: dict[str, str]) -> str | None:
    """Resolve ``binary`` against the filesystem or ``env['PATH']``."""
    if Path(binary).is_file():
        return binary
    env_path = env.get("PATH")
    if env_path == os.environ.get("PATH"):
        return shutil.which(binary)
    return shutil.which(binary, path=env_path)


def run_sim_process(
    cmd: list[str],
    *,
    work_dir: Path,
    env: dict[str, str],
    timeout: float | None,
) -> tuple[int, str]:
    """Run a simulator command via `executor.local.run_subprocess` and return `(returncode, log)`."""
    outcome = run_subprocess(cmd, cwd=work_dir, env=env, timeout=timeout)
    log = merge_sim_log(work_dir, outcome.get("stdout") or "", outcome.get("stderr") or "")
    if not log and outcome.get("log"):
        log = str(outcome["log"])
    return int(outcome["returncode"]), log


def save_npz_waves(path: Path, waves: dict[str, Wave]) -> None:
    """Persist a `{name: Wave}` dictionary as `<path>` (`.npz`) + sibling `.json`."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    arrays: dict[str, np.ndarray] = {}
    names = list(waves)
    phase_flags: list[bool] = []
    for index, name in enumerate(names):
        wave = waves[name]
        arrays[f"x{index}"] = wave.x
        arrays[f"y{index}"] = wave.y
        phase_flags.append(wave.phase is not None)
        if wave.phase is not None:
            arrays[f"p{index}"] = wave.phase
    path.with_suffix(".json").write_text(
        json.dumps({"names": names, "phase": phase_flags}),
        encoding="utf-8",
    )
    np.savez(path, **arrays)


def load_npz_waves(path: Path) -> dict[str, Wave]:
    """Load waves written by :func:`save_npz_waves`."""
    path = Path(path)
    meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    with np.load(path) as data:
        waves: dict[str, Wave] = {}
        for index, name in enumerate(meta["names"]):
            phase = np.array(data[f"p{index}"]) if meta["phase"][index] else None
            waves[name] = Wave(np.array(data[f"x{index}"]), np.array(data[f"y{index}"]), phase)
    return waves
