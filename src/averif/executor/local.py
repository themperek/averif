"""Local subprocess simulator runner.

Simulator adapters (`sim/*.py`) own argv and cwd. The executor acquires a
license slot around `adapter.run(...)` before the subprocess starts.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any


def run_subprocess(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = 600,
) -> dict[str, Any]:
    """Thin wrapper kept for future shared local launch policy."""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "returncode": 124,
            "stdout": exc.stdout or "",
            "stderr": exc.stderr or "",
            "log": f"timed out after {timeout}s",
        }
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout or "",
        "stderr": proc.stderr or "",
        "log": "\n".join(part for part in (proc.stdout, proc.stderr) if part),
    }
