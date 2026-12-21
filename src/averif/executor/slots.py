"""Cross-process license slot locks via fcntl.flock."""

from __future__ import annotations

import fcntl
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator


def resolve_max_jobs(configured: int) -> int:
    """Return effective job cap; `AVERIF_MAX_JOBS` overrides project.toml."""
    raw = os.environ.get("AVERIF_MAX_JOBS")
    if raw is not None and str(raw).strip() != "":
        return max(1, int(raw))
    return max(1, int(configured))


class Slot:
    """One held license slot (open fd with LOCK_EX + in-process lock)."""

    def __init__(
        self,
        index: int,
        path: Path,
        fd: int,
        local_lock: threading.Lock,
        *,
        on_release: Callable[[], None] | None = None,
    ):
        self.index = index
        self.path = path
        self._fd = fd
        self._local_lock = local_lock
        self._on_release = on_release
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._local_lock.release()
            if self._on_release is not None:
                try:
                    self._on_release()
                except Exception:
                    pass


class SlotPool:
    """Acquire one of `max_jobs` lock files (`slot-00.lock` …) under `slots_dir`.

    Uses `fcntl.flock` for cross-process caps and a matching per-slot
    `threading.Lock` so in-process thread pools cannot double-claim the same
    slot file (Linux flock is not always exclusive across fds in one process).
    """

    def __init__(self, slots_dir: str | Path, max_jobs: int, *, poll_s: float = 0.05):
        self.max_jobs = resolve_max_jobs(max_jobs)
        self.slots_dir = Path(slots_dir).expanduser()
        if not self.slots_dir.is_absolute():
            self.slots_dir = self.slots_dir.resolve()
        self.slots_dir.mkdir(parents=True, exist_ok=True)
        self.poll_s = float(poll_s)
        self._paths: list[Path] = []
        self._local_locks: list[threading.Lock] = []
        self._in_use = 0
        self._in_use_lock = threading.Lock()
        for index in range(self.max_jobs):
            path = self.slots_dir / f"slot-{index:02d}.lock"
            path.touch(exist_ok=True)
            self._paths.append(path)
            self._local_locks.append(threading.Lock())

    @property
    def in_use(self) -> int:
        with self._in_use_lock:
            return self._in_use

    def _note_acquired(self) -> None:
        with self._in_use_lock:
            self._in_use += 1

    def _note_released(self) -> None:
        with self._in_use_lock:
            self._in_use = max(0, self._in_use - 1)

    def try_acquire(self) -> Slot | None:
        """Non-blocking attempt. Returns None when every slot is held."""
        for index, path in enumerate(self._paths):
            local = self._local_locks[index]
            if not local.acquire(blocking=False):
                continue
            fd = os.open(path, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                local.release()
                continue
            except OSError:
                os.close(fd)
                local.release()
                raise
            self._note_acquired()
            return Slot(index, path, fd, local, on_release=self._note_released)
        return None

    @contextmanager
    def acquire(
        self,
        *,
        on_wait: Callable[[], None] | None = None,
        deadline: float | None = None,
    ) -> Iterator[Slot]:
        """Block until a slot is free. Calls `on_wait` once before the first sleep."""
        waited = False
        while True:
            slot = self.try_acquire()
            if slot is not None:
                try:
                    yield slot
                finally:
                    slot.release()
                return
            if not waited and on_wait is not None:
                on_wait()
                waited = True
            delay = self.poll_s
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Slot wait exceeded license check deadline")
                delay = min(delay, remaining)
            time.sleep(delay)
