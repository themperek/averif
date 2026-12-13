"""Live invocation progress snapshot (progress.txt / progress.json)."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


def progress_enabled() -> bool:
    """Stderr progress line (one line per ``log_interval_s`` when stderr is not a
    terminal); disable with ``AVERIF_PROGRESS=0``."""
    raw = os.environ.get("AVERIF_PROGRESS", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


class ProgressTracker:
    """Thread-safe counters rewritten to ``progress.txt`` / ``progress.json``."""

    def __init__(
        self,
        directory: Path,
        *,
        invocation: str | None = None,
        echo: bool | None = None,
        max_jobs: int = 1,
        throttle_s: float = 0.5,
        log_interval_s: float = 30.0,
        slots_in_use: Callable[[], int] | None = None,
    ):
        self.directory = Path(directory)
        self.invocation = invocation or self.directory.name
        self.echo = progress_enabled() if echo is None else bool(echo)
        self.max_jobs = max(1, int(max_jobs))
        self.throttle_s = float(throttle_s)
        self.log_interval_s = float(log_interval_s)
        self._slots_in_use = slots_in_use or (lambda: 0)
        self._lock = threading.Lock()
        self.phase = "starting"
        self.nodes_total = 0
        self.nodes_done = 0
        self.started = 0
        self.finished = 0
        self.cached = 0
        self.failed = 0
        self.waiting_slot = 0
        self.slot_wait_s = 0.0
        self._active: set[str] = set()
        self._anon_running = 0
        self._last_write = 0.0
        self._last_stderr = ""
        self._tty = sys.stderr.isatty()
        self._last_echo = -float("inf")
        self.directory.mkdir(parents=True, exist_ok=True)

    @property
    def running(self) -> int:
        return len(self._active) + self._anon_running

    def set_phase(self, phase: str, *, flush: bool = True) -> None:
        with self._lock:
            self.phase = phase
            if flush:
                self._write_unlocked(force=True)

    def node_done(self) -> None:
        with self._lock:
            self.nodes_done += 1
            self._write_unlocked(force=True)

    def note(self, event: str, **fields: Any) -> None:
        """Update counters from an EventLog event name."""
        force = event in {"finished", "failed", "interrupted", "cached"}
        with self._lock:
            if event == "queued":
                self.nodes_total += 1
            elif event == "started":
                self.started += 1
                sid = _sim_id(fields)
                if sid:
                    self._active.add(sid)
                else:
                    self._anon_running += 1
            elif event == "finished":
                self.finished += 1
                self._close_sim(fields)
                self.slot_wait_s += _slot_wait(fields)
            elif event == "failed":
                self.failed += 1
                self._close_sim(fields)
                self.slot_wait_s += _slot_wait(fields)
                force = True
            elif event == "cached":
                self.cached += 1
            elif event == "waiting_slot":
                self.waiting_slot += 1
            elif event == "interrupted":
                self.phase = "interrupted"
                force = True
            self._write_unlocked(force=force)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_unlocked()

    def _close_sim(self, fields: dict[str, Any]) -> None:
        sid = _sim_id(fields)
        if sid and sid in self._active:
            self._active.discard(sid)
        elif self._anon_running > 0 and not sid:
            self._anon_running -= 1

    def _snapshot_unlocked(self) -> dict[str, Any]:
        running = len(self._active) + self._anon_running
        try:
            slots = int(self._slots_in_use())
        except Exception:
            slots = 0
        return {
            "invocation": self.invocation,
            "phase": self.phase,
            "nodes_done": self.nodes_done,
            "nodes_total": self.nodes_total,
            "sims": {
                "started": self.started,
                "finished": self.finished,
                "cached": self.cached,
                "failed": self.failed,
                "running": running,
            },
            "parallel": {"slots_in_use": slots, "max_jobs": self.max_jobs},
            "waiting_slot": self.waiting_slot,
            "slot_wait_s": round(self.slot_wait_s, 3),
            "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    def _write_unlocked(self, *, force: bool) -> None:
        now = time.monotonic()
        if not force and (now - self._last_write) < self.throttle_s:
            return
        self._last_write = now
        data = self._snapshot_unlocked()
        txt = format_progress_text(data)
        try:
            (self.directory / "progress.json").write_text(
                json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            (self.directory / "progress.txt").write_text(txt + "\n", encoding="utf-8")
        except OSError:
            return
        if self.echo:
            self._echo_unlocked(data, now)

    def _echo_unlocked(self, data: dict[str, Any], now: float) -> None:
        line = format_progress_line(data)
        if line == self._last_stderr:
            return
        final = data["phase"] in {"done", "interrupted"}
        if self._tty:
            self._last_stderr = line
            print(line, end="\n" if final else "\r", file=sys.stderr, flush=True)
            return
        if not final and (now - self._last_echo) < self.log_interval_s:
            return
        self._last_stderr = line
        self._last_echo = now
        print(line, file=sys.stderr, flush=True)


def format_progress_text(data: dict[str, Any]) -> str:
    sims = data.get("sims") or {}
    parallel = data.get("parallel") or {}
    return "\n".join(
        [
            f"invocation: {data.get('invocation', '')}",
            f"phase: {data.get('phase', '')}",
            f"nodes: {data.get('nodes_done', 0)}/{data.get('nodes_total', 0)} done",
            (
                f"sims: started={sims.get('started', 0)} finished={sims.get('finished', 0)} "
                f"cached={sims.get('cached', 0)} failed={sims.get('failed', 0)} "
                f"running={sims.get('running', 0)}"
            ),
            f"parallel: {parallel.get('slots_in_use', 0)}/{parallel.get('max_jobs', 1)} slots",
            f"waiting_slot: {data.get('waiting_slot', 0)}",
            f"slot_wait_s: {float(data.get('slot_wait_s') or 0.0):.3f}",
            f"updated: {data.get('updated', '')}",
        ]
    )


def format_progress_line(data: dict[str, Any]) -> str:
    sims = data.get("sims") or {}
    parallel = data.get("parallel") or {}
    wait = float(data.get("slot_wait_s") or 0.0)
    return (
        f"averif [{data.get('phase', '?')}] "
        f"nodes {data.get('nodes_done', 0)}/{data.get('nodes_total', 0)} "
        f"slot_wait {wait:.1f}s "
        f"run={sims.get('running', 0)} "
        f"done={sims.get('finished', 0)} "
        f"cache={sims.get('cached', 0)} "
        f"fail={sims.get('failed', 0)} "
        f"slots {parallel.get('slots_in_use', 0)}/{parallel.get('max_jobs', 1)}"
    )


def _slot_wait(fields: dict[str, Any]) -> float:
    try:
        return max(0.0, float(fields.get("slot_wait_s") or 0.0))
    except (TypeError, ValueError):
        return 0.0


def _sim_id(fields: dict[str, Any]) -> str:
    sim = fields.get("sim")
    return str(sim) if sim else ""
