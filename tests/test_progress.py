"""Live progress.txt / progress.json updates during runs."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from averif.executor.events import EventLog
from averif.executor.progress import ProgressTracker, format_progress_text
from averif.executor.slots import SlotPool


def test_progress_tracker_counts_sims(tmp_path: Path):
    tracker = ProgressTracker(tmp_path, echo=False, max_jobs=4, throttle_s=0.0)
    tracker.set_phase("running")
    log = EventLog(tmp_path / "events.jsonl", progress=tracker)
    log.emit("queued", check="O1")
    log.emit("queued", check="O1")
    log.emit("started", sim="abc", analysis="tran")
    log.emit("started", sim="def", analysis="tran")
    assert tracker.snapshot()["sims"]["running"] == 2
    log.emit("finished", sim="abc", analysis="tran")
    assert tracker.snapshot()["sims"]["running"] == 1
    log.emit("cached", sim="ghi", analysis="tran", store=True)
    log.emit("finished", sim="ghi", analysis="tran")  # cache path: no started
    assert tracker.snapshot()["sims"]["running"] == 1
    assert tracker.snapshot()["sims"]["cached"] == 1
    tracker.node_done()
    data = json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))
    assert data["nodes_total"] == 2
    assert data["nodes_done"] == 1
    assert data["phase"] == "running"
    text = (tmp_path / "progress.txt").read_text(encoding="utf-8")
    assert "nodes: 1/2 done" in text
    assert "running=1" in text


def test_slots_in_use_reflected(tmp_path: Path):
    pool = SlotPool(tmp_path / "slots", max_jobs=2)
    tracker = ProgressTracker(
        tmp_path,
        echo=False,
        max_jobs=pool.max_jobs,
        throttle_s=0.0,
        slots_in_use=lambda: pool.in_use,
    )
    assert pool.in_use == 0
    with pool.acquire():
        tracker.note("started", sim="x")
        snap = tracker.snapshot()
        assert snap["parallel"]["slots_in_use"] == 1
        assert snap["parallel"]["max_jobs"] == 2
    assert pool.in_use == 0


def test_progress_echo_without_terminal_logs_sparse_lines(tmp_path: Path, capsys):
    tracker = ProgressTracker(tmp_path, echo=True, max_jobs=4, throttle_s=0.0, log_interval_s=3600.0)
    tracker.set_phase("running")
    for index in range(20):
        tracker.note("started", sim=f"s{index}")
        tracker.note("finished", sim=f"s{index}")
    tracker.node_done()
    tracker.set_phase("done")
    tracker.set_phase("done")
    err = capsys.readouterr().err
    assert "\r" not in err
    assert [line.split("]")[0] for line in err.splitlines()] == ["averif [running", "averif [done"]


def test_progress_line_sums_slot_wait(tmp_path: Path):
    from averif.executor.progress import format_progress_line

    tracker = ProgressTracker(tmp_path, echo=False, max_jobs=8, throttle_s=0.0)
    tracker.note("finished", sim="a", slot_wait_s=12.5)
    tracker.note("failed", sim="b", slot_wait_s=3.25)
    data = tracker.snapshot()
    assert data["slot_wait_s"] == pytest.approx(15.75)
    line = format_progress_line(data)
    assert "nodes 0/0" in line
    assert "slot_wait 15.8s" in line


def test_format_progress_text_shape():
    text = format_progress_text(
        {
            "invocation": "inv",
            "phase": "running",
            "nodes_done": 3,
            "nodes_total": 10,
            "sims": {"started": 5, "finished": 4, "cached": 1, "failed": 0, "running": 1},
            "parallel": {"slots_in_use": 1, "max_jobs": 8},
            "waiting_slot": 0,
            "updated": "2026-11-15T00:00:00Z",
        }
    )
    assert "invocation: inv" in text
    assert "parallel: 1/8 slots" in text


def test_fake_run_writes_progress_done(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AVERIF_SEQUENTIAL", "1")
    monkeypatch.setenv("AVERIF_PROGRESS", "0")
    from averif.planner import LoadedProject
    from averif.runner import Engine, new_invocation

    root = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    loaded = LoadedProject(root)
    plan = loaded.plan("ota_5t", only=["P1"], corner="tt")
    plan.project.slots_dir = str(tmp_path / "slots")
    _name, directory = new_invocation(tmp_path / "store", plan.design.name, "run")
    engine = Engine(plan, directory, simulate=True, engine_name="fake")
    code = engine.execute()
    assert code in (0, 1, 2)
    progress = directory / "progress.txt"
    assert progress.is_file()
    text = progress.read_text(encoding="utf-8")
    assert "phase: done" in text
    data = json.loads((directory / "progress.json").read_text(encoding="utf-8"))
    assert data["phase"] == "done"
    assert data["nodes_done"] >= 1
    assert data["nodes_total"] >= 1
