"""License slot flock contention and scheduler smoke tests."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest

from averif.executor.license import LicenseCheck
from averif.executor.sim_runner import SimExecutor
from averif.executor.slots import SlotPool, resolve_max_jobs
from averif.measure import DependencyNotReady
from averif.planner import LoadedProject
from averif.runner import Engine, new_invocation
from averif.sim.base import Rendered, SimRequest
from averif.store.runs import RunStore


@pytest.fixture
def gated_run(tmp_path, monkeypatch):
    monkeypatch.delenv("AVERIF_MAX_JOBS", raising=False)
    store = RunStore(tmp_path / "store")
    slots = SlotPool(tmp_path / "slots", 1)
    script = tmp_path / "check license.sh"
    adapter = Mock(version_tag="test")
    adapter.name = "spectre"
    adapter.version.return_value = "test"
    adapter.render.return_value = Rendered("test\n", "top.scs")
    adapter.dataset.return_value = {}
    executor = SimExecutor(
        adapter=adapter, store=store, slots=slots, events=Mock(),
        license_check=LicenseCheck(script, tmp_path, 12),
    )
    request = SimRequest("ac", tmp_path / "tb", tmp_path / "dut", None, {}, ("out",), {}, "tt")

    def run():
        return executor.execute(
            request, deck_dir=tmp_path, wave_dir=store.root / "waves", check_id="A", leaf="tt"
        )

    def install(body):
        script.write_text(f"#!/bin/sh\n{body}\n")
        script.chmod(0o700)

    return executor, run, install


def test_license_retry_releases_slot_and_skips_duplicate_and_cache(gated_run, tmp_path, monkeypatch):
    executor, run, install = gated_run
    install('echo probe >> probes\n[ -f busy ] && exit 0\ntouch busy\nexit 1')
    clock = Mock()
    clock.monotonic.return_value = 0

    def sleep(delay):
        assert executor.slots.in_use == 0
        clock.monotonic.return_value += delay

    clock.sleep.side_effect = sleep
    monkeypatch.setattr("averif.executor.license.time", clock)
    launching = threading.Event()
    joined = threading.Event()
    claim = executor._flight.claim

    def note_claim(*args):
        state, value = claim(*args)
        if state == "wait":
            joined.set()
        return state, value

    monkeypatch.setattr(executor._flight, "claim", note_claim)

    def launch(rendered, path):
        assert executor.slots.in_use == 1
        launching.set()
        assert joined.wait(3)
        (path / "raw").mkdir(exist_ok=True)
        (path / "raw" / "result").touch()
        return {"ok": True}

    executor.adapter.run.side_effect = launch
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(run)
        assert launching.wait(3)
        second = pool.submit(run)
        assert not first.result().cached
        assert second.result().cached
    assert run().cached
    assert (tmp_path / "probes").read_text().splitlines() == ["probe", "probe"]
    assert executor.slots.in_use == 0
    events = executor.events.emit.call_args_list
    assert [call.args[0] for call in events] == ["waiting_license", "started", "finished", "cached", "cached"]
    assert events[2].kwargs["license_wait_s"] == pytest.approx(clock.monotonic.return_value)
    assert events[2].kwargs["slot_wait_s"] == 0


@pytest.mark.parametrize("body, reason", [
    (None, "Cannot run license check"),
    ("echo offline >&2; exit 2", "offline"),
    ("exit 42", "exited with 42"),
    ("exit 1", "wait expired"),
])
def test_license_failure_skips_launch(gated_run, monkeypatch, body, reason):
    executor, run, install = gated_run
    if body:
        install(body)
    clock = Mock()
    clock.monotonic.return_value = 0

    def sleep(delay):
        assert executor.slots.in_use == 0
        clock.monotonic.return_value += delay

    clock.sleep.side_effect = sleep
    monkeypatch.setattr("averif.executor.license.time", clock)
    with pytest.raises(DependencyNotReady, match=reason):
        run()
    if body == "exit 1":
        assert clock.monotonic.return_value == 12
    executor.adapter.run.assert_not_called()
    assert executor.slots.in_use == 0
    assert executor.events.emit.call_args.args == ("failed",)
    assert executor.events.emit.call_args.kwargs["simulator_s"] == 0


def test_license_probe_timeout(gated_run, monkeypatch):
    executor, run, _ = gated_run
    probe = Mock(side_effect=subprocess.TimeoutExpired("check", 10))
    monkeypatch.setattr("averif.executor.license.subprocess.run", probe)
    with pytest.raises(DependencyNotReady, match="License check timed out"):
        run()
    assert probe.call_args.kwargs["timeout"] == 10
    assert executor.slots.in_use == 0
    executor.adapter.run.assert_not_called()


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
