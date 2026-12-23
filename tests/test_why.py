"""Short failure reasons, check counts, and `averif why`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from averif.checks import aggregate_checks, format_check_line
from averif.cli import main
from averif.errors import PlanError
from averif.labels import set_label
from averif.measure import Context, DependencyNotReady, measure
from averif.reasons import short_reason, simulator_failure
from averif.report import render_markdown
from averif.spec import Spec, gt
from averif.store.table import write_results
from averif.why import explain_check

_SPECTRE_TAIL = " | ".join(
    [
        "Notice from spectre during circuit read-in.",
        'ERROR (SFE-23): "/home/user/proj/store/invocations/x/waves/C1/top.scs" 12: node vout is floating',
        "spectre terminated prematurely due to fatal error.",
        "/home/user/proj/store/invocations/x/waves/C1/sim.log",
    ]
)
_NGSPICE_TAIL = (
    "fatal error in ngspice: library /home/pdk/models/cornerMOSlv.lib not found"
    " | /home/pdk/models/cornerMOSlv.lib"
)
_INVALID = "threshold_energy endpoints do not bracket a transition"


@measure(unit="V")
def _volts(ctx):
    return 1.0


def _row(check: str, *, status: str, value: float | None, reason: str = "", corner: str = "tt") -> dict:
    return {
        "check": check,
        "status": status,
        "reason": reason,
        "simulator": "spectre",
        "value": value,
        "corner": corner,
        "axes": {},
        "unit": "V",
    }


def test_short_reason_strips_log_tail_and_keeps_invalid():
    short = short_reason(_SPECTRE_TAIL)
    assert "ERROR (SFE-23)" in short
    assert "top.scs" in short
    assert "/home/" not in short
    assert "\n" not in short
    assert "|" not in short
    assert short_reason(_INVALID) == _INVALID
    message = simulator_failure("spectre", _SPECTRE_TAIL)
    assert message.startswith("spectre: ERROR (SFE-23)")
    assert "/home/" not in message
    assert len(message) <= 160


def test_short_reason_skips_spectre_boilerplate_for_concrete_diagnostic():
    log = "\n".join(
        [
            "spectre: because of the following error(s):",
            "Error found by spectre during transient analysis `tran'.",
            "    FATAL (SPECTRE-25): Simulation terminated by SIGTERM.",
            "spectre terminated prematurely due to fatal error.",
        ]
    )
    msg = simulator_failure("spectre", log)
    assert "FATAL (SPECTRE-25)" in msg
    assert "because of the following" not in msg


def test_summary_counts_bad_conditions_and_dominant_reason():
    spec = Spec("demo")
    spec.check(id="C1", text="baseline", measure=_volts, limit=gt("0 V"))
    spec.check(id="H1", text="gain", measure=_volts, limit=gt("2 V"))
    spec.check(id="C2", text="uses gain", measure=_volts, limit=gt("0 V"), requires=["H1"])
    other = "ngspice: analysis 'stb' requires spectre"
    rows = [
        _row("C1", status="not_evaluated", value=None, reason=_SPECTRE_TAIL, corner="ff"),
        _row("C1", status="not_evaluated", value=None, reason=_SPECTRE_TAIL, corner="ss"),
        _row("C1", status="not_evaluated", value=None, reason=other, corner="tt"),
        _row("C1", status="ok", value=1.0, corner="tt"),
        _row("H1", status="ok", value=0.1, corner="tt"),
        _row("C2", status="ok", value=1.0, corner="tt"),
    ]
    summarized = {item["id"]: item for item in aggregate_checks(spec.checks, rows)}
    failed = summarized["C1"]
    assert failed["status"] == "NOT_EVALUATED"
    assert failed["n_points"] == 4
    assert failed["n_bad"] == 3
    assert "ERROR (SFE-23)" in failed["reason"]
    assert "/home/" not in failed["reason"]
    line = format_check_line(failed)
    assert line.startswith("C1     NOT_EVALUATED")
    assert "3/4" in line
    assert "NOT_EVALUATED  NOT_EVALUATED" not in line
    passed = summarized["H1"]
    assert passed["status"] == "FAIL"
    assert "V" in format_check_line(passed)
    blocked = summarized["C2"]
    assert blocked["status"] == "NOT_USABLE"
    assert "requires H1" in format_check_line(blocked)


def test_scorecard_attention_uses_count_and_short_reason():
    document = {
        "invocation": "inv",
        "verdict": "INCOMPLETE",
        "design": {"name": "demo", "parameters": {}},
        "counts": {"passed": 0, "failed": 0, "not_evaluated": 1, "not_usable": 0, "info": 0},
        "provenance": {"engine": "spectre", "n_simulated": 1},
        "checks": [
            {
                "id": "C1",
                "status": "NOT_EVALUATED",
                "text": "baseline",
                "simulator": "spectre",
                "display_value": "",
                "limit": "> 0 V",
                "margin_pct": None,
                "worst_condition": {},
                "reason": _SPECTRE_TAIL,
                "n_points": 4,
                "n_bad": 2,
            }
        ],
    }
    text = render_markdown(document)
    assert "(2/4)" in text
    assert "ERROR (SFE-23)" in text
    assert "/home/" not in text


def test_context_keeps_failed_sim_hash():
    def handler(*_args, **_kwargs):
        raise DependencyNotReady("spectre: boom", sim_hash="abc123")

    ctx = Context(mode="real", params={}, sim_handler=handler)
    with pytest.raises(DependencyNotReady):
        ctx.sim("tran")
    assert ctx.failed_sims == ["abc123"]


def _point(
    *,
    status: str,
    reason: str,
    corner: str,
    mc: int | None = None,
    sims: list[str] | None = None,
    axes: dict | None = None,
    value: float | None = None,
) -> dict:
    return {
        "check": "C1",
        "measure": "charge",
        "measure_hash": "h",
        "value": value,
        "unit": "V",
        "status": status,
        "reason": reason,
        "sims": list(sims or []),
        "marks": [],
        "corner": corner,
        "mc": mc,
        "axes": dict(axes or {}),
    }


def _remember(store: Path, sim_hash: str, work: Path) -> None:
    work.mkdir(parents=True, exist_ok=True)
    rel = str(work.resolve().relative_to(store.resolve()))
    line = json.dumps({"hash": sim_hash, "path": rel}) + "\n"
    with (store / "sim_index.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(line)


def test_why_groups_reasons_and_finds_logs(tmp_path: Path):
    store = tmp_path / "store"
    invocation = store / "invocations" / "20261116-120000_demo_run"
    invocation.mkdir(parents=True)
    spectre_hash = "a" * 64
    ngspice_hash = "b" * 64
    spectre_dir = invocation / "waves" / "C1" / "ff__tran"
    ngspice_dir = invocation / "waves" / "C1" / "tt__tran"
    need_dir = invocation / "waves" / "_need" / "ff__mc001__tran"
    _remember(store, spectre_hash, spectre_dir)
    (spectre_dir / "sim.log").write_text("ERROR (SFE-23): node vout is floating\n", encoding="utf-8")
    _remember(store, ngspice_hash, ngspice_dir)
    (ngspice_dir / "sim.log").write_text("fatal error in ngspice\n", encoding="utf-8")
    need_dir.mkdir(parents=True)
    (need_dir / "sim.log").write_text("need failed\n", encoding="utf-8")
    (need_dir / "meta.json").write_text(
        json.dumps({"status": "failed", "corner": "ff", "mc": 1, "check": "_need"}) + "\n",
        encoding="utf-8",
    )
    (invocation / "events.jsonl").write_text(
        json.dumps(
            {
                "event": "failed",
                "sim": ngspice_hash,
                "corner": "tt",
                "analysis": "tran",
                "reason": _NGSPICE_TAIL,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    write_results(
        invocation / "results.parquet",
        [
            _point(status="not_evaluated", reason=_SPECTRE_TAIL, corner="ff", sims=[spectre_hash], axes={"q_in": -1.6e-19}),
            _point(status="not_evaluated", reason=_SPECTRE_TAIL, corner="ss", sims=[]),
            _point(status="not_evaluated", reason=_NGSPICE_TAIL, corner="tt", sims=[]),
            _point(status="invalid", reason=_INVALID, corner="ff", mc=1, sims=[]),
            _point(status="ok", reason="", corner="tt", value=1.0, sims=[]),
        ],
        {
            "invocation": invocation.name,
            "design": "demo",
            "design_hash": "abc",
            "git_commit": "",
            "git_dirty": False,
            "created": "2026-11-16T12:00:00Z",
        },
    )
    text = explain_check(invocation, "C1", store_path=store)
    assert "NOT_EVALUATED" in text
    assert "4/5" in text
    assert text.count("ERROR (SFE-23)") == 1
    assert "/home/" not in text
    assert "corner=ff" in text
    assert "corner=ss" in text
    assert "q_in=" in text
    assert "cond.q_in" not in text
    assert "fatal error in ngspice" in text
    assert _INVALID in text
    assert "waves/C1/ff__tran/sim.log" in text
    assert "waves/C1/tt__tran/sim.log" in text
    assert "waves/_need/ff__mc001__tran/sim.log" in text
    assert text.count("sim.log") == 3


def test_why_follows_need_to_sim_log(tmp_path: Path):
    store = tmp_path / "store"
    invocation = store / "invocations" / "20261116-120000_demo_run"
    invocation.mkdir(parents=True)
    sim_hash = "d" * 64
    work = invocation / "waves" / "_need" / "mc__mc019__tran_hit"
    _remember(store, sim_hash, work)
    (work / "sim.log").write_text("need log\n", encoding="utf-8")
    need = _point(
        status="invalid",
        reason="endpoints do not bracket a transition",
        corner="mc",
        mc=19,
        sims=[sim_hash],
    )
    need["check"] = ""
    need["measure"] = "threshold_energy"
    parent = _point(
        status="not_evaluated",
        reason="threshold_energy endpoints do not bracket a transition",
        corner="mc",
        mc=19,
        sims=[],
    )
    write_results(
        invocation / "results.parquet",
        [need, parent],
        {
            "invocation": invocation.name,
            "design": "demo",
            "design_hash": "abc",
            "git_commit": "",
            "git_dirty": False,
            "created": "2026-11-16T12:00:00Z",
        },
    )
    text = explain_check(invocation, "C1", store_path=store)
    assert "waves/_need/mc__mc019__tran_hit/sim.log" in text
    assert text.split("log  ", 1)[1].startswith("/")


def test_why_evaluated_check_reports_limit(tmp_path: Path):
    store = tmp_path / "store"
    invocation = store / "invocations" / "20261116-120000_demo_run"
    invocation.mkdir(parents=True)
    write_results(
        invocation / "results.parquet",
        [_point(status="ok", reason="", corner="tt", value=0.023)],
        {
            "invocation": invocation.name,
            "design": "demo",
            "design_hash": "abc",
            "git_commit": "",
            "git_dirty": False,
            "created": "2026-11-16T12:00:00Z",
        },
    )
    import yaml

    (invocation / "scorecard.yaml").write_text(
        yaml.safe_dump(
            {
                "checks": [
                    {
                        "id": "C1",
                        "status": "FAIL",
                        "display_value": "23.1 dB",
                        "limit": "> 38 dB",
                        "worst_condition": {"corner": "tt"},
                        "reason": "",
                        "requires": [{"id": "H1", "status": "FAIL"}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    text = explain_check(invocation, "C1", store_path=store)
    assert "FAIL" in text
    assert "23.1 dB" in text
    assert "> 38 dB" in text
    assert "corner=tt" in text
    assert "requires  H1" in text
    assert "all 1 conditions evaluated" in text


def test_why_passing_check_logs_the_need(tmp_path: Path):
    store = tmp_path / "store"
    invocation = store / "invocations" / "20261116-120000_demo_run"
    invocation.mkdir(parents=True)
    sim_hash = "e" * 64
    work = invocation / "waves" / "_need" / "tt__tran"
    _remember(store, sim_hash, work)
    (work / "sim.log").write_text("ok\n", encoding="utf-8")
    parent = _point(status="ok", reason="", corner="tt", value=1.0, sims=[])
    parent["axes"] = {"polarity": "e"}
    need = _point(status="ok", reason="", corner="tt", value=1.0, sims=[sim_hash], axes={"trim_code": 0})
    need["check"] = ""
    need["measure"] = "threshold_energy"
    write_results(
        invocation / "results.parquet",
        [parent, need],
        {
            "invocation": invocation.name,
            "design": "demo",
            "design_hash": "abc",
            "git_commit": "",
            "git_dirty": False,
            "created": "2026-11-16T12:00:00Z",
        },
    )
    text = explain_check(invocation, "C1", store_path=store)
    assert "all 1 conditions evaluated" in text
    assert "threshold_energy" in text
    assert "trim_code=0" in text
    assert "waves/_need/tt__tran/sim.log" in text


def test_cli_why_defaults_to_latest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "project.toml").write_text('[project]\nname = "demo"\n[store]\npath = "store"\n', encoding="utf-8")
    (root / "spec.py").write_text("from averif.spec import Spec\nspec = Spec('demo')\n", encoding="utf-8")
    store = root / "store"
    invocation = store / "invocations" / "20261116-120000_demo_run"
    invocation.mkdir(parents=True)
    sim_hash = "c" * 64
    work = invocation / "waves" / "C1" / "ff__tran"
    _remember(store, sim_hash, work)
    (work / "sim.log").write_text("ERROR (SFE-23): node vout is floating\n", encoding="utf-8")
    write_results(
        invocation / "results.parquet",
        [_point(status="not_evaluated", reason=_SPECTRE_TAIL, corner="ff", sims=[sim_hash])],
        {
            "invocation": invocation.name,
            "design": "demo",
            "design_hash": "abc",
            "git_commit": "",
            "git_dirty": False,
            "created": "2026-11-16T12:00:00Z",
        },
    )
    set_label(store, "latest", invocation.name)
    monkeypatch.chdir(root)
    assert main(["why", "C1"]) == 0
    out = capsys.readouterr().out
    assert "1/1" in out
    assert "ERROR (SFE-23)" in out
    assert "sim.log" in out
    assert "/home/" not in out
    assert main(["why", "NOPE"]) == 3
