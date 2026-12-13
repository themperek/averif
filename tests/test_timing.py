"""Execution timing events and timing.md summary."""

from __future__ import annotations

import json
from pathlib import Path

from averif.executor.timing import render_timing_markdown, summarize_events, write_timing_summary
from averif.planner import LoadedProject
from averif.runner import Engine, new_invocation


def test_write_timing_summary_from_events(tmp_path: Path):
    events_path = tmp_path / "events.jsonl"
    lines = [
        {"event": "invocation_started", "ts": "2026-11-15T10:00:00+00:00"},
        {
            "event": "node_finished",
            "ts": "2026-11-15T10:00:02+00:00",
            "check": "S1",
            "corner": "tt",
            "mc": None,
            "duration_s": 1.5,
        },
        {
            "event": "finished",
            "ts": "2026-11-15T10:00:01.5+00:00",
            "sim": "abcdef0123456789",
            "analysis": "ac",
            "corner": "tt",
            "duration_s": 1.25,
            "slot_wait_s": 0.1,
            "simulator_s": 1.0,
        },
        {
            "event": "invocation_finished",
            "ts": "2026-11-15T10:00:03+00:00",
            "duration_s": 3.0,
        },
    ]
    events_path.write_text(
        "".join(json.dumps(item) + "\n" for item in lines),
        encoding="utf-8",
    )
    summary = write_timing_summary(tmp_path)
    assert summary["wall_s"] == 3.0
    assert summary["sims"][0]["duration_s"] == 1.25
    assert summary["nodes"][0]["check"] == "S1"
    text = (tmp_path / "timing.md").read_text(encoding="utf-8")
    assert "# Timing" in text
    assert "3.000 s" in text
    assert "`ac`" in text
    assert render_timing_markdown(summarize_events(lines)).startswith("# Timing")


def test_fake_run_writes_timing_and_durations(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AVERIF_SEQUENTIAL", "1")
    monkeypatch.setenv("AVERIF_PROGRESS", "0")
    root = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    loaded = LoadedProject(root)
    plan = loaded.plan("ota_5t", only=["P1"], corner="tt")
    plan.project.slots_dir = str(tmp_path / "slots")
    _name, directory = new_invocation(tmp_path / "store", plan.design.name, "run")
    engine = Engine(plan, directory, simulate=True, engine_name="fake")
    code = engine.execute()
    assert code in (0, 1, 2)

    events = [
        json.loads(line)
        for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    kinds = [item["event"] for item in events]
    assert "invocation_started" in kinds
    assert "invocation_finished" in kinds
    assert "node_started" in kinds
    assert "node_finished" in kinds
    finished = [item for item in events if item["event"] == "finished"]
    assert finished
    assert "duration_s" in finished[0]
    assert "simulator_s" in finished[0]
    assert "slot_wait_s" in finished[0]
    assert float(finished[0]["duration_s"]) >= 0.0

    timing = directory / "timing.md"
    assert timing.is_file()
    text = timing.read_text(encoding="utf-8")
    assert "Wall clock" in text

    import yaml

    score = yaml.safe_load((directory / "scorecard.yaml").read_text(encoding="utf-8"))
    assert "wall_s" in score["provenance"]
    assert float(score["provenance"]["wall_s"]) >= 0.0


def test_scorecard_simulator_follows_engine(tmp_path: Path, monkeypatch):
    """`.cir` checks keep the plan route, but the scorecard names the engine that ran."""
    import yaml

    monkeypatch.setenv("AVERIF_SEQUENTIAL", "1")
    monkeypatch.setenv("AVERIF_PROGRESS", "0")
    root = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    loaded = LoadedProject(root)
    plan = loaded.plan("ota_5t", only=["P1", "S2"], corner="tt")
    assert plan.simulator_for("P1") == "ngspice"
    assert plan.simulator_for("S2") == "spectre"
    plan.project.slots_dir = str(tmp_path / "slots")
    _name, directory = new_invocation(tmp_path / "store", plan.design.name, "run")
    engine = Engine(plan, directory, simulate=True, engine_name="fake")
    code = engine.execute()
    assert code in (0, 1, 2)

    score = yaml.safe_load((directory / "scorecard.yaml").read_text(encoding="utf-8"))
    assert score["provenance"]["engine"] == "fake"
    assert score["provenance"]["synthetic"] is True
    assert score["verdict"] in {"PASS", "FAIL", "INCOMPLETE"}
    by_id = {item["id"]: item["simulator"] for item in score["checks"]}
    assert by_id == {"P1": "fake", "S2": "fake"}
    text = (directory / "scorecard.md").read_text(encoding="utf-8")
    assert "| `fake` |" in text
    assert "fake engine, synthetic data" in text
    plan_md = (directory / "plan.md").read_text(encoding="utf-8")
    assert "`ngspice`" in plan_md
    assert "`spectre`" in plan_md
