"""Labels, compare, publish, and cache gc."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from averif.compare import compare_scorecards
from averif.errors import PlanError
from averif.labels import get_label, list_labels, mark_latest, rename_invocation_for_keep, set_label
from averif.publish import publish_invocation
from averif.runner import resolve_invocation
from averif.store.runs import RunStore


def _scorecard(
    path: Path,
    *,
    invocation: str,
    checks: list[dict],
    verdict: str = "PASS",
    parameters: dict | None = None,
) -> None:
    path.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": 1,
        "invocation": invocation,
        "created": "2026-11-14T00:00:00Z",
        "project": "demo",
        "design": {"name": "demo", "design_hash": "abc", "parameters": dict(parameters or {})},
        "provenance": {"engine": "fake", "git_commit": "deadbeef", "git_dirty": False, "n_simulated": 1},
        "verdict": verdict,
        "counts": {"total": len(checks), "passed": 0, "failed": 0, "not_evaluated": 0, "not_usable": 0},
        "checks": checks,
    }
    (path / "scorecard.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    (path / "scorecard.md").write_text(f"# {invocation}\n", encoding="utf-8")


def test_mark_latest_and_keep(tmp_path: Path):
    store = tmp_path / "store"
    inv = store / "invocations" / "20261114-120000_demo_run"
    inv.mkdir(parents=True)
    mark_latest(store, inv)
    assert get_label(store, "latest") == inv.resolve()
    assert get_label(store, "current") == inv.resolve()
    set_label(store, "v3", inv)
    assert get_label(store, "v3") == inv.resolve()
    assert ("v3", inv.name) in list_labels(store)
    assert resolve_invocation("v3", store=store) == inv.resolve()
    assert resolve_invocation("latest", store=store) == inv.resolve()


def test_keep_postfixes_invocation_directory(tmp_path: Path):
    store = tmp_path / "store"
    inv = store / "invocations" / "20261114-120000_demo_run"
    inv.mkdir(parents=True)
    (inv / "scorecard.yaml").write_text("invocation: 20261114-120000_demo_run\nverdict: PASS\n", encoding="utf-8")
    mark_latest(store, inv)
    renamed = rename_invocation_for_keep(store, inv, "ngspice_mc100")
    assert renamed.name == "20261114-120000_demo_run__ngspice_mc100"
    assert renamed.is_dir()
    assert not inv.exists()
    assert get_label(store, "ngspice_mc100") == renamed
    assert get_label(store, "latest") == renamed
    assert get_label(store, "current") == renamed
    # Idempotent: keeping again under the same label does not stack suffixes.
    again = rename_invocation_for_keep(store, renamed, "ngspice_mc100")
    assert again == renamed
    # Re-keep under a new label replaces the previous postfix.
    other = rename_invocation_for_keep(store, renamed, "baseline")
    assert other.name == "20261114-120000_demo_run__baseline"
    assert get_label(store, "latest") == other


def test_compare_detects_new_fail(tmp_path: Path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    _scorecard(
        a,
        invocation="a",
        checks=[{"id": "S1", "status": "PASS", "display_value": "40 dB", "value": 40.0, "unit": "dB", "margin_pct": 5.0, "text": "gain"}],
    )
    _scorecard(
        b,
        invocation="b",
        checks=[{"id": "S1", "status": "FAIL", "display_value": "20 dB", "value": 20.0, "unit": "dB", "margin_pct": -10.0, "text": "gain"}],
        verdict="FAIL",
    )
    report, code = compare_scorecards(a, b)
    assert code == 1
    assert "S1" in report
    assert "1 check(s) newly FAIL" in report
    assert (b / "compare.md").is_file()
    assert "newly FAIL" in (b / "compare.md").read_text(encoding="utf-8")


def test_compare_no_regression(tmp_path: Path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    check = {"id": "S1", "status": "PASS", "display_value": "40 dB", "value": 40.0, "unit": "dB", "margin_pct": 5.0, "text": "gain"}
    _scorecard(a, invocation="a", checks=[check], parameters={"ibias": 20e-6})
    _scorecard(b, invocation="b", checks=[{**check, "value": 42.0, "display_value": "42 dB"}], parameters={"ibias": 20e-6})
    report, code = compare_scorecards(a, b)
    assert code == 0
    assert "none" in report
    assert "identical" in report
    assert (b / "compare.md").is_file()


def test_compare_shows_parameter_diffs(tmp_path: Path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    check = {"id": "S1", "status": "PASS", "display_value": "40 dB", "value": 40.0, "unit": "dB", "margin_pct": 5.0, "text": "gain"}
    _scorecard(a, invocation="a", checks=[check], parameters={"ibias": 20e-6, "vdd": 1.2})
    _scorecard(b, invocation="b", checks=[check], parameters={"ibias": 15e-6, "vdd": 1.2})
    report, code = compare_scorecards(a, b, write=True)
    assert code == 0
    assert "## Parameters" in report
    assert "`ibias`" in report
    assert "15u" in report or "1.5e-05" in report
    assert "`vdd`" not in report.split("## Parameters")[1].split("| ID |")[0] or "Differing" in report
    # Only differing params listed: ibias yes, vdd no in the diff table body.
    section = report.split("## Parameters")[1].split("| ID |")[0]
    assert "`ibias`" in section
    assert "`vdd`" not in section
    assert "[A `a`](" in report
    assert "[B `b`](" in report
    assert "../a/scorecard.md" in report or "a/scorecard.md" in report
    assert "scorecard.md" in (b / "compare.md").read_text(encoding="utf-8")


def test_compare_three_invocations(tmp_path: Path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    c = tmp_path / "c"
    check = {"id": "S1", "status": "PASS", "display_value": "40 dB", "value": 40.0, "unit": "dB", "margin_pct": 5.0, "text": "gain"}
    _scorecard(a, invocation="a", checks=[check], parameters={"ibias": 20e-6})
    _scorecard(b, invocation="b", checks=[{**check, "value": 41.0, "display_value": "41 dB"}], parameters={"ibias": 15e-6})
    _scorecard(
        c,
        invocation="c",
        checks=[{"id": "S1", "status": "FAIL", "display_value": "10 dB", "value": 10.0, "unit": "dB", "margin_pct": -20.0, "text": "gain"}],
        parameters={"ibias": 10e-6},
        verdict="FAIL",
    )
    report, code = compare_scorecards(a, b, c, write=True)
    assert code == 1
    assert "vs" in report
    assert "Status C" in report
    assert "`ibias`" in report
    assert "[C `c`](" in report
    assert (c / "compare.md").is_file()
    assert "newly FAIL vs baseline A" in report


def test_compare_explains_sweep_vs_run(tmp_path: Path):
    """Same base ibias must not hide that B is a sweep with a worse overview P1."""
    a = tmp_path / "a"
    b = tmp_path / "b"
    check = {
        "id": "P1",
        "status": "PASS",
        "display_value": "43.92 uA",
        "value": 43.92e-6,
        "unit": "A",
        "margin_pct": 12.0,
        "text": "iq",
    }
    _scorecard(a, invocation="a", checks=[check], parameters={"ibias": 20e-6})
    sweep_check = {
        **check,
        "status": "FAIL",
        "display_value": "87.84 uA",
        "value": 87.84e-6,
        "margin_pct": -75.0,
        "worst_condition": {"corner": "tt", "temperature": 125.0, "ibias": 40e-6},
    }
    b.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": 1,
        "invocation": "b",
        "created": "2026-11-14T00:00:00Z",
        "project": "demo",
        "design": {"name": "demo", "design_hash": "abc", "parameters": {"ibias": 20e-6}},
        "provenance": {
            "engine": "fake",
            "git_commit": "deadbeef",
            "git_dirty": False,
            "n_simulated": 1,
            "filter": {"profile": "opt", "vary": ["ibias=10u:40u:4"]},
        },
        "verdict": "FAIL",
        "counts": {"total": 1, "passed": 0, "failed": 1, "not_evaluated": 0, "not_usable": 0},
        "checks": [sweep_check],
        "sensitivity": [{"vary": {"ibias": 40e-6}, "checks": {"P1": {"status": "FAIL"}}}],
    }
    (b / "scorecard.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    (b / "scorecard.md").write_text("# b\n", encoding="utf-8")

    report, code = compare_scorecards(a, b, write=True)
    assert code == 1
    assert "kind `run`" in report
    assert "kind `sweep (ibias=10u:40u:4)`" in report
    assert "## How to read" in report
    assert "worst point across that grid" in report
    assert "**B vary:** `ibias=10u:40u:4`" in report
    assert "identical across invocations" in report
    assert "Measured B (worst across sweep)" in report
    assert "87.84 uA @" in report
    assert "ibias=40u" in report
    assert "temperature=125" in report
    assert "scorecard.md" in (b / "compare.md").read_text(encoding="utf-8")


def test_compare_prints_worst_condition_and_a_corner_shift(tmp_path: Path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    base = {
        "id": "T1",
        "status": "PASS",
        "display_value": "12 ns",
        "value": 12e-9,
        "unit": "s",
        "margin_pct": 4.0,
        "text": "delay",
        "worst_condition": {"corner": "fnsp", "factor": 1.0},
    }
    _scorecard(a, invocation="a", checks=[base])
    moved = {
        **base,
        "display_value": "15.6 ns",
        "value": 15.6e-9,
        "worst_condition": {"corner": "ss", "factor": 1.0},
    }
    _scorecard(b, invocation="b", checks=[moved])
    report, code = compare_scorecards(a, b)
    assert code == 0
    assert "12 ns @ corner=fnsp" in report
    assert "15.6 ns @ corner=ss" in report
    assert "Δ is worst minus worst" in report
    assert "`fnsp` on A" in report
    assert "`ss` on B" in report


def test_compare_stops_when_check_ids_are_disjoint(tmp_path: Path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    _scorecard(
        a,
        invocation="a",
        checks=[{"id": "T1", "status": "PASS", "display_value": "1", "value": 1.0, "text": "delay"}],
        parameters={"l_m1": 2.4e-7},
    )
    _scorecard(
        b,
        invocation="b",
        checks=[{"id": "V3_eye", "status": "PASS", "display_value": "2", "value": 2.0, "text": "eye"}],
        parameters={"l_m1": 9e-7},
    )
    report, code = compare_scorecards(a, b, write=True)
    assert code == 0
    assert "do not share a check id" in report
    assert "different measurements" in report
    assert "| ID |" not in report
    assert "`l_m1`" in report


def test_overview_names_worst_and_extreme():
    from averif.report import render_markdown

    document = {
        "invocation": "inv",
        "verdict": "PASS",
        "counts": {"passed": 1, "failed": 0, "not_evaluated": 0, "not_usable": 0, "info": 1},
        "provenance": {"engine": "fake", "n_simulated": 1},
        "design": {"name": "demo", "parameters": {"ibias": 20e-6}},
        "checks": [
            {
                "id": "P1",
                "status": "PASS",
                "text": "current",
                "simulator": "fake",
                "display_value": "20 uA",
                "limit": "< 40 uA",
                "margin_pct": 10.0,
                "worst_condition": {"corner": "tt"},
                "informative": False,
            },
            {
                "id": "N1",
                "status": "INFO",
                "text": "noise",
                "simulator": "fake",
                "display_value": "1 mV",
                "limit": "",
                "margin_pct": None,
                "worst_condition": {"corner": "ss"},
                "informative": True,
            },
        ],
    }
    text = render_markdown(document)
    assert "worst point against the limit" in text
    assert "### Limited" in text
    assert "| Worst |" in text
    assert "### Informative" in text
    assert "| Extreme |" in text
    assert "proposed" not in text

    # Explicit confirmed requirements render just like legacy scorecards.
    document["counts"]["proposed"] = 0
    for check in document["checks"]:
        check["requirement_status"] = "confirmed"
    assert render_markdown(document) == text


def test_set_label_refuses_to_retarget_without_force(tmp_path: Path):
    store = tmp_path / "store"
    first = store / "invocations" / "20261114-120000_demo_run"
    second = store / "invocations" / "20261114-130000_demo_run"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    set_label(store, "v2_signoff", first)
    with pytest.raises(PlanError, match="--force"):
        set_label(store, "v2_signoff", second)
    assert get_label(store, "v2_signoff") == first.resolve()
    set_label(store, "v2_signoff", second, force=True)
    assert get_label(store, "v2_signoff") == second.resolve()
    mark_latest(store, first)
    mark_latest(store, second)
    assert get_label(store, "latest") == second.resolve()


def test_list_labels_prints_filter_and_design_hash(tmp_path: Path, monkeypatch, capsys):
    from averif.cli import main

    root = tmp_path / "proj"
    root.mkdir()
    (root / "project.toml").write_text(
        '[project]\nname = "demo"\n[store]\npath = "store"\n',
        encoding="utf-8",
    )
    (root / "spec.py").write_text(
        "from averif.spec import Spec\nspec = Spec('demo')\n",
        encoding="utf-8",
    )
    store = root / "store"
    inv = store / "invocations" / "20261114-120000_demo_run"
    _scorecard(inv, invocation=inv.name, checks=[])
    document = yaml.safe_load((inv / "scorecard.yaml").read_text(encoding="utf-8"))
    document["design"]["design_hash"] = "abc123"
    document["provenance"]["filter"] = {"profile": "signoff", "tags": ["signoff"]}
    (inv / "scorecard.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    set_label(store, "orig_pvt", inv)
    monkeypatch.chdir(root)
    assert main(["list", "labels"]) == 0
    out = capsys.readouterr().out
    assert "orig_pvt" in out
    assert "profile=signoff" in out
    assert "design_hash=abc123" in out


def test_publish_copies_scorecard(tmp_path: Path):
    inv = tmp_path / "inv"
    _scorecard(inv, invocation="inv", checks=[])
    dest = publish_invocation(inv, tmp_path / "reports", name="v3")
    assert (dest / "scorecard.md").is_file()
    assert (dest / "scorecard.yaml").is_file()


def test_cache_gc_removes_unref_raw(tmp_path: Path):
    store_root = tmp_path / "store"
    store = RunStore(store_root)
    old_work = store_root / "invocations" / "20200101-000000_demo_run" / "waves" / "C1" / "tt__ac"
    old = store.prepare(
        "aa" * 32,
        work_dir=old_work,
        deck_name="deck.cir",
        deck_text="* old\n",
        inputs={},
        meta={"created": "2020-01-01T00:00:00Z"},
    )
    (old.raw_dir / "ac.raw").write_bytes(b"x")

    # Recent invocation referencing a different hash keeps that one.
    keep_hash = "bb" * 32
    kept_work = store_root / "invocations" / "20261114-120000_demo_run" / "waves" / "C1" / "tt__ac"
    kept = store.prepare(
        keep_hash,
        work_dir=kept_work,
        deck_name="deck.cir",
        deck_text="* kept\n",
        inputs={},
        meta={"created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
    )
    (kept.raw_dir / "ac.raw").write_bytes(b"y")
    for record in (old, kept):
        ahdl = record.path / "top.ahdlSimDB"
        ahdl.mkdir()
        (ahdl / "psp.so").write_bytes(b"so")

    inv = store_root / "invocations" / "20261114-120000_demo_run"
    inv.mkdir(parents=True, exist_ok=True)
    (inv / "events.jsonl").write_text(
        json.dumps({"event": "finished", "sim": keep_hash}) + "\n",
        encoding="utf-8",
    )

    removed, n_keep, ahdl_removed = store.gc_raw_keep_days(keep_days=30)
    assert removed == 1
    assert n_keep >= 1
    assert ahdl_removed == 2
    assert not old.raw_dir.is_dir()
    assert kept.raw_dir.is_dir()
    assert not (old.path / "top.ahdlSimDB").exists()
    assert not (kept.path / "top.ahdlSimDB").exists()


def test_cli_keep_and_compare(tmp_path: Path, monkeypatch):
    from averif import cli

    root = tmp_path / "proj"
    root.mkdir()
    (root / "project.toml").write_text(
        "\n".join(
            [
                '[project]',
                'name = "proj"',
                '[simulator]',
                'default = "fake"',
                '[corners]',
                'default = ["tt"]',
                '[corners.files]',
                'tt = "models.cir"',
                '[store]',
                'path = "store"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    (root / "models.cir").write_text("*\n", encoding="utf-8")
    (root / "design.toml").write_text(
        "\n".join(
            [
                'name = "demo"',
                'netlist = "dut.cir"',
                '[testbenches]',
                'tb = "tb.cir"',
                '[analyses]',
                'ac = "tb"',
                '[parameters]',
                'temperature = 27',
                "",
            ]
        ),
        encoding="utf-8",
    )
    (root / "dut.cir").write_text(".subckt x a\n.ends\n", encoding="utf-8")
    (root / "tb.cir").write_text("*\n", encoding="utf-8")
    (root / "spec.py").write_text(
        'from averif.spec import Spec\nspec = Spec("demo")\n',
        encoding="utf-8",
    )
    store = root / "store"
    a = store / "invocations" / "20261114-100000_demo_run"
    b = store / "invocations" / "20261114-110000_demo_run"
    _scorecard(
        a,
        invocation=a.name,
        checks=[{"id": "S1", "status": "PASS", "display_value": "40 dB", "value": 40.0, "unit": "dB", "margin_pct": 5.0, "text": "gain"}],
    )
    _scorecard(
        b,
        invocation=b.name,
        checks=[{"id": "S1", "status": "PASS", "display_value": "42 dB", "value": 42.0, "unit": "dB", "margin_pct": 8.0, "text": "gain"}],
    )
    mark_latest(store, b)
    monkeypatch.chdir(root)
    assert cli.main(["keep", "--as", "v3"]) == 0
    kept = get_label(store, "v3")
    assert kept is not None
    assert kept.name == "20261114-110000_demo_run__v3"
    assert kept.is_dir()
    assert not b.exists()
    assert get_label(store, "latest") == kept
    assert cli.main(["compare", "v3", "latest"]) == 0
    assert cli.main(["publish", "v3", "reports"]) == 0
    assert (root / "reports" / "v3" / "scorecard.md").is_file()
    assert cli.main(["cache", "gc", "--keep-days", "30"]) == 0
    assert cli.main(["list", "labels"]) == 0
