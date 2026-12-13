"""events.jsonl writer and live progress formatting."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from averif.executor.progress import ProgressTracker


class EventLog:
    """Thread-safe append-only JSONL event stream for an invocation."""

    def __init__(self, path: Path, *, echo: bool = False, progress: ProgressTracker | None = None):
        self.path = Path(path)
        self.echo = echo
        self.progress = progress
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch()

    def emit(self, event: str, **fields: Any) -> dict[str, Any]:
        record: dict[str, Any] = {
            "event": event,
            "ts": datetime.now(timezone.utc).isoformat(),
            **fields,
        }
        line = json.dumps(record, default=_json_default) + "\n"
        with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)
        if self.progress is not None:
            try:
                self.progress.note(event, **fields)
            except Exception:
                pass
        if self.echo:
            print(_format_line(record), flush=True)
        return record


def iter_events(path: Path) -> list[dict[str, Any]]:
    """Read valid JSON object records from an ``events.jsonl`` file."""
    path = Path(path)
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            events.append(record)
    return events


def load_events(path: Path) -> list[dict[str, Any]]:
    """Load all event records from ``events.jsonl``."""
    return iter_events(path)


def count_events(path: Path, event: str) -> int:
    return sum(1 for record in iter_events(path) if record.get("event") == event)


def _format_line(record: dict[str, Any]) -> str:
    event = record.get("event", "?")
    bits = [str(event)]
    for key in ("check", "analysis", "sim", "corner", "slot", "reason"):
        if key in record and record[key] is not None:
            value = record[key]
            if key == "sim" and isinstance(value, str) and len(value) > 12:
                value = value[:12]
            bits.append(f"{key}={value}")
    return " ".join(bits)


def _json_default(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")
