"""Unified single-flight coalescing and cached simulation execution service."""

from __future__ import annotations

import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Generic, TypeVar

from averif.errors import PlanError
from averif.executor.events import EventLog
from averif.executor.license import LicenseCheck
from averif.executor.slots import SlotPool
from averif.executor.timing import round_s
from averif.measure import DependencyNotReady, Wave
from averif.reasons import short_reason, simulator_failure
from averif.sim.base import SimRequest, Simulator
from averif.store.runs import RunStore, SimRecord
from averif.store.wave_links import allocate_sim_dir

K = TypeVar("K")
V = TypeVar("V")


class SingleFlight(Generic[K, V]):
    """Coalesce concurrent in-process work sharing the same key."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._inflight: dict[K, threading.Event] = {}

    def claim(self, key: K, check: Callable[[], V | None]) -> tuple[str, V | threading.Event | None]:
        """Atomically check ``check()`` or claim/join an in-flight slot for ``key``.

        Returns ``("hit", value)``, ``("wait", event)``, or ``("owner", None)``.
        """
        with self._lock:
            existing = check()
            if existing is not None:
                return "hit", existing
            if key in self._inflight:
                return "wait", self._inflight[key]
            self._inflight[key] = threading.Event()
            return "owner", None

    def release(self, key: K) -> None:
        """Notify any waiters for ``key`` and remove its in-flight marker."""
        with self._lock:
            event = self._inflight.pop(key, None)
        if event is not None:
            event.set()


@dataclass
class SimExecution:
    """Result of executing (or retrieving from cache) one `SimRequest`."""

    waves: dict[str, Wave]
    sim_hash: str
    work_dir: Path
    deck: Path
    cached: bool
    oppoint: Any = None


def _load_dataset(adapter: Any, raw_dir: Path, request: SimRequest) -> dict[str, Wave]:
    if request.mc is not None and request.mc_chunk_count > 1:
        try:
            return adapter.dataset(raw_dir, request.save, request.resolved, mc=request.mc)
        except TypeError:
            pass
    return adapter.dataset(raw_dir, request.save, request.resolved)


def _load_oppoint(adapter: Any, raw_dir: Path, request: SimRequest | None = None) -> Any:
    loader = getattr(adapter, "oppoint", None)
    if not callable(loader):
        return None
    try:
        if request is not None and request.mc is not None and request.mc_chunk_count > 1:
            try:
                return loader(raw_dir, mc=request.mc)
            except TypeError:
                pass
        return loader(raw_dir)
    except Exception:
        return None


class SimExecutor:
    """Render, hash, cache-lookup, slot-lock, run, and load waveforms for any `Simulator`."""

    def __init__(
        self,
        *,
        adapter: Simulator,
        store: RunStore,
        slots: SlotPool | None = None,
        license_check: LicenseCheck | None = None,
        events: EventLog | None = None,
        simulate: bool = True,
    ):
        self.adapter = adapter
        self.store = store
        self.slots = slots
        self.license_check = license_check
        self.events = events
        self.simulate = simulate
        self._flight: SingleFlight[str, SimRecord] = SingleFlight()

    def _emit(self, event: str, **fields: Any) -> None:
        if self.events is not None:
            self.events.emit(event, **fields)

    def execute(
        self,
        request: SimRequest,
        *,
        deck_dir: Path,
        wave_dir: Path | Callable[[], Path],
        check_id: str,
        leaf: str,
    ) -> SimExecution:
        """Run or reuse one simulation request; raises `DependencyNotReady` on runtime failure."""
        try:
            rendered = self.adapter.render(request)
        except PlanError:
            raise
        except Exception as exc:
            message = short_reason(str(exc))
            self._emit(
                "failed",
                sim="",
                analysis=request.analysis,
                corner=request.corner,
                reason=message,
                duration_s=0.0,
                slot_wait_s=0.0,
                simulator_s=0.0,
            )
            raise DependencyNotReady(message) from exc

        sim_hash, inputs, _files = self.store.compute_hash(
            deck_text=rendered.text,
            deck_dir=deck_dir,
            seed_files=rendered.seed_files,
            search_paths=rendered.search_paths,
            simulator=self.adapter.name,
            simulator_version=self.adapter.version(),
            version_tag=self.adapter.version_tag,
            extra_files=rendered.extra_files or None,
        )

        if not self.simulate:
            cached = self.store.lookup(sim_hash)
            if cached is not None:
                self._emit(
                    "cached",
                    sim=sim_hash,
                    analysis=request.analysis,
                    corner=request.corner,
                    store=True,
                )
                waves = _load_dataset(self.adapter, cached.raw_dir, request)
                return SimExecution(
                    waves=waves,
                    sim_hash=sim_hash,
                    work_dir=cached.path,
                    deck=_deck_path(cached.path, rendered.filename),
                    cached=True,
                    oppoint=_load_oppoint(self.adapter, cached.raw_dir, request),
                )
            raise DependencyNotReady(
                f"no cached raw/ for {request.analysis} ({sim_hash[:12]}); re-run or restore waves/",
                sim_hash=sim_hash,
            )

        state, token = self._flight.claim(sim_hash, lambda: self.store.lookup(sim_hash))
        if state == "hit":
            assert isinstance(token, SimRecord)
            self._emit(
                "cached",
                sim=sim_hash,
                analysis=request.analysis,
                corner=request.corner,
                store=True,
            )
            waves = _load_dataset(self.adapter, token.raw_dir, request)
            return SimExecution(
                waves=waves,
                sim_hash=sim_hash,
                work_dir=token.path,
                deck=_deck_path(token.path, rendered.filename),
                cached=True,
                oppoint=_load_oppoint(self.adapter, token.raw_dir, request),
            )

        if state == "wait":
            assert isinstance(token, threading.Event)
            token.wait()
            cached = self.store.lookup(sim_hash)
            if cached is not None:
                self._emit(
                    "cached",
                    sim=sim_hash,
                    analysis=request.analysis,
                    corner=request.corner,
                    store=True,
                )
                waves = _load_dataset(self.adapter, cached.raw_dir, request)
                return SimExecution(
                    waves=waves,
                    sim_hash=sim_hash,
                    work_dir=cached.path,
                    deck=_deck_path(cached.path, rendered.filename),
                    cached=True,
                    oppoint=_load_oppoint(self.adapter, cached.raw_dir, request),
                )
            raise DependencyNotReady(
                f"{self.adapter.name} peer run failed for {sim_hash[:12]}",
                sim_hash=sim_hash,
            )

        slot_wait_s = 0.0
        license_timing: dict[str, float] = {}
        started = False
        simulator_s = 0.0
        record: SimRecord | None = None
        t0 = time.perf_counter()
        try:
            target_waves = wave_dir() if callable(wave_dir) else Path(wave_dir)
            work_dir = allocate_sim_dir(
                target_waves, sim_hash=sim_hash, check_id=check_id, leaf=leaf
            )
            record = self.store.prepare(
                sim_hash,
                work_dir=work_dir,
                deck_name=rendered.filename,
                deck_text=rendered.text,
                inputs=inputs,
                extra_files=rendered.extra_files or None,
                meta={
                    "analysis": request.analysis,
                    "corner": request.corner,
                    "mc": request.mc,
                    **(
                        {
                            "mc_chunk_start": request.mc_chunk_start,
                            "mc_chunk_count": request.mc_chunk_count,
                        }
                        if request.mc_chunk_count > 1 and request.mc_chunk_start is not None
                        else {}
                    ),
                    "params": request.params,
                    "save": list(request.save),
                    "resolved": request.resolved,
                    "simulator": self.adapter.name,
                    "status": "running",
                    "check": check_id or "_need",
                    "leaf": work_dir.name,
                },
            )

            waited = False

            def _on_wait() -> None:
                nonlocal waited
                if waited:
                    return
                waited = True
                self._emit(
                    "waiting_slot",
                    sim=sim_hash,
                    analysis=request.analysis,
                    corner=request.corner,
                    max_jobs=self.slots.max_jobs if self.slots is not None else 1,
                )

            def _on_busy() -> None:
                self._emit("waiting_license", sim=sim_hash, analysis=request.analysis, corner=request.corner)

            t0 = time.perf_counter()
            if self.license_check is not None:
                slot_cm = self.license_check.acquire(self.slots, _on_wait, _on_busy, license_timing)
            elif self.slots is not None and self.adapter.name != "fake":
                slot_cm = self.slots.acquire(on_wait=_on_wait)
            else:
                slot_cm = nullcontext(None)
            with slot_cm as slot:
                if waited:
                    slot_wait_s = round_s(time.perf_counter() - t0 - license_timing.get("license_wait_s", 0))
                start_fields: dict[str, Any] = {
                    "sim": sim_hash,
                    "analysis": request.analysis,
                    "corner": request.corner,
                    "mc": request.mc,
                }
                if slot is not None:
                    start_fields["slot"] = slot.index
                self._emit("started", **start_fields)
                started = True
                t_sim = time.perf_counter()
                result = self.adapter.run(rendered, record.path)
                simulator_s = round_s(time.perf_counter() - t_sim)

            self.store.write_log(record, result.get("log") or "")
            if not result.get("ok"):
                duration_s = round_s(time.perf_counter() - t0)
                self.store.update_meta(
                    record,
                    status="failed",
                    returncode=result.get("returncode"),
                    **license_timing,
                    duration_s=duration_s,
                    slot_wait_s=slot_wait_s,
                    simulator_s=simulator_s,
                )
                message = simulator_failure(self.adapter.name, result.get("log") or "")
                self._emit(
                    "failed",
                    sim=sim_hash,
                    analysis=request.analysis,
                    corner=request.corner,
                    reason=message,
                    **license_timing,
                    duration_s=duration_s,
                    slot_wait_s=slot_wait_s,
                    simulator_s=simulator_s,
                )
                raise DependencyNotReady(message, sim_hash=sim_hash)

            waves = _load_dataset(self.adapter, record.raw_dir, request)
            duration_s = round_s(time.perf_counter() - t0)
            self.store.update_meta(
                record,
                status="ok",
                **license_timing,
                resolved=request.resolved,
                save=list(request.save),
                duration_s=duration_s,
                slot_wait_s=slot_wait_s,
                simulator_s=simulator_s,
            )
            self._emit(
                "finished",
                **license_timing,
                sim=sim_hash,
                analysis=request.analysis,
                corner=request.corner,
                duration_s=duration_s,
                slot_wait_s=slot_wait_s,
                simulator_s=simulator_s,
            )
            return SimExecution(
                waves=waves,
                sim_hash=sim_hash,
                work_dir=record.path,
                deck=_deck_path(record.path, rendered.filename),
                cached=False,
                oppoint=_load_oppoint(self.adapter, record.raw_dir, request),
            )
        except DependencyNotReady:
            raise
        except Exception as exc:
            duration_s = round_s(time.perf_counter() - t0)
            if record is not None:
                try:
                    if license_timing and not started:
                        slot_wait_s = round_s(max(0, duration_s - license_timing["license_wait_s"]))
                    self.store.update_meta(
                        record,
                        status="failed",
                        **license_timing,
                        duration_s=duration_s,
                        slot_wait_s=slot_wait_s,
                        simulator_s=simulator_s,
                    )
                    if license_timing and not started:
                        self.store.write_log(record, str(exc))
                except OSError:
                    pass
            message = short_reason(str(exc))
            self._emit(
                "failed",
                sim=sim_hash,
                analysis=request.analysis,
                corner=request.corner,
                reason=message,
                **license_timing,
                duration_s=duration_s,
                slot_wait_s=slot_wait_s,
                simulator_s=simulator_s,
            )
            raise DependencyNotReady(message, sim_hash=sim_hash) from exc
        finally:
            self._flight.release(sim_hash)


def _deck_path(work_dir: Path, filename: str) -> Path:
    path = work_dir / filename
    if path.is_file():
        return path
    for name in ("top.cir", "top.scs", "top.sim", "fake_request.json"):
        alt = work_dir / name
        if alt.is_file():
            return alt
    return path
