"""License slot flock contention and scheduler smoke tests."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from averif.executor.slots import SlotPool, resolve_max_jobs
from averif.planner import LoadedProject
from averif.runner import Engine, new_invocation


def test_resolve_max_jobs_env_override(monkeypatch):
    monkeypatch.setenv("AVERIF_MAX_JOBS", "3")
    assert resolve_max_jobs(16) == 3
    monkeypatch.delenv("AVERIF_MAX_JOBS")
    assert resolve_max_jobs(8) == 8
    assert resolve_max_jobs(0) == 1


def test_slot_cap_serializes_two_jobs(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("AVERIF_MAX_JOBS", raising=False)
    pool = SlotPool(tmp_path / "slots", max_jobs=1, poll_s=0.01)
    order: list[str] = []
    barrier = threading.Barrier(2)

    def worker(name: str) -> None:
        barrier.wait()
        with pool.acquire():
            order.append(f"{name}-enter")
            time.sleep(0.12)
            order.append(f"{name}-exit")

    threads = [threading.Thread(target=worker, args=("a",)), threading.Thread(target=worker, args=("b",))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()

    assert order in (
        ["a-enter", "a-exit", "b-enter", "b-exit"],
        ["b-enter", "b-exit", "a-enter", "a-exit"],
    )


def test_two_slots_allow_overlap(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("AVERIF_MAX_JOBS", raising=False)
    pool = SlotPool(tmp_path / "slots", max_jobs=2, poll_s=0.01)
    both_inside = threading.Barrier(2, timeout=5)
    seen: list[int] = []

    def worker() -> None:
        with pool.acquire() as slot:
            seen.append(slot.index)
            both_inside.wait()  # both holders must be in critical section together

    threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert sorted(seen) == [0, 1]


def test_waiting_slot_callback(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("AVERIF_MAX_JOBS", raising=False)
    pool = SlotPool(tmp_path / "slots", max_jobs=1, poll_s=0.01)
    waits: list[int] = []
    released = threading.Event()

    def holder() -> None:
        with pool.acquire():
            released.wait(timeout=2)

    thread = threading.Thread(target=holder)
    thread.start()
    time.sleep(0.05)

    def on_wait() -> None:
        waits.append(1)
        released.set()

    with pool.acquire(on_wait=on_wait):
        pass
    thread.join(timeout=5)
    assert waits == [1]


def test_parallel_fake_run_emits_queued(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("AVERIF_SEQUENTIAL", raising=False)
    monkeypatch.delenv("AVERIF_MAX_JOBS", raising=False)
    root = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    loaded = LoadedProject(root)
    plan = loaded.plan("ota_5t", only=["S1", "P1"])
    # Isolate slots so the test does not contend with other processes.
    plan.project.max_jobs = 2
    plan.project.slots_dir = str(tmp_path / "slots")
    _name, directory = new_invocation(tmp_path / "store", plan.design.name, "run")
    engine = Engine(plan, directory, simulate=True, engine_name="fake")
    code = engine.execute()
    assert code in (0, 1, 2)
    text = (directory / "events.jsonl").read_text(encoding="utf-8")
    assert '"event": "queued"' in text
    assert '"event": "started"' in text
    assert '"event": "finished"' in text
    assert '"event": "node_finished"' in text
    assert '"duration_s"' in text
    assert (directory / "results.parquet").is_file()
    assert (directory / "scorecard.yaml").is_file()
    assert (directory / "timing.md").is_file()


def test_sequential_fallback(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("AVERIF_SEQUENTIAL", "1")
    root = Path(__file__).resolve().parents[1] / "examples" / "ihp_comparator_adv"
    loaded = LoadedProject(root)
    plan = loaded.plan("latched_comparator", only=["R1"], corner="tt")
    plan.project.slots_dir = str(tmp_path / "slots")
    _name, directory = new_invocation(tmp_path / "store", plan.design.name, "run")
    engine = Engine(plan, directory, simulate=True, engine_name="fake")
    code = engine.execute()
    assert code in (0, 1, 2)
    text = (directory / "events.jsonl").read_text(encoding="utf-8")
    assert '"event": "queued"' in text
