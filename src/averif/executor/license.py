"""Optional site policy for admitting a Spectre job to a shared licence pool."""

from __future__ import annotations

import random
import subprocess
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from averif.config import ProjectConfig
from averif.executor.slots import Slot, SlotPool
from averif.executor.timing import round_s


def _remaining(deadline: float) -> float:
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("License check wait expired")
    return seconds


@dataclass(frozen=True)
class LicenseCheck:
    script: Path
    root: Path
    timeout: int

    @classmethod
    def for_simulator(cls, project: ProjectConfig, name: str) -> LicenseCheck | None:
        if name != "spectre" or project.spectre_license_check is None:
            return None
        return cls(project.spectre_license_check, project.root, project.spectre_license_check_timeout)

    def _probe(self, remaining: float) -> bool:
        try:
            result = subprocess.run(
                [str(self.script)], cwd=self.root, timeout=min(10, remaining),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                text=True, errors="replace",
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"License check timed out: {self.script}") from exc
        except OSError as exc:
            raise RuntimeError(f"Cannot run license check: {exc}") from exc
        if result.returncode not in (0, 1):
            detail = result.stderr.strip() or str(self.script)
            raise RuntimeError(f"License check exited with {result.returncode}: {detail}")
        return result.returncode == 0

    @contextmanager
    def acquire(
        self, slots: SlotPool | None, on_wait: Callable[[], None],
        on_busy: Callable[[], None], timing: dict[str, float],
    ) -> Iterator[Slot | None]:
        """Keep the approved slot through launch, but never hold one during backoff."""
        deadline = None
        wait_s = 0.0
        while True:
            slot_cm = slots.acquire(on_wait=on_wait, deadline=deadline) if slots else nullcontext(None)
            with slot_cm as slot:
                start = time.monotonic()
                first = deadline is None
                if deadline is None:
                    deadline = start + self.timeout
                try:
                    ready = self._probe(_remaining(deadline))
                finally:
                    wait_s += time.monotonic() - start
                    timing["license_wait_s"] = round_s(wait_s)
                if ready:
                    _remaining(deadline)
                    yield slot
                    return

            if first:
                on_busy()
            start = time.monotonic()
            time.sleep(min(random.uniform(4.5, 5.5), _remaining(deadline)))
            wait_s += time.monotonic() - start
            timing["license_wait_s"] = round_s(wait_s)
            _remaining(deadline)
