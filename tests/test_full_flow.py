"""Dual-engine (ngspice + Spectre) full-flow verification tests on examples/ota_full_flow.

Layers:
1. Always-on structural & deck-rendering tests (no simulator binary required):
   verify planning, routing, and rendered ngspice/Spectre decks for every analysis.
2. `@pytest.mark.ngspice` end-to-end full flow (plan -> run smoke/opt/signoff ->
   sim -> sweep -> multi-design compare -> why -> check --from -> report ->
   publish -> cache gc -> Python API).
3. `@pytest.mark.spectre` end-to-end full flow (including Spectre-native `stb`
   with `iprobe` and MC `mismatch`) plus ngspice-vs-Spectre numerical correlation.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

import averif
from averif import cli
from averif.executor.events import count_events
from averif.planner import LoadedProject
from averif.report import load_scorecard, scorecard_engine
from averif.sim import create_adapter
from averif.sim.base import SimRequest

_EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "ota_full_flow"
_HAS_NGSPICE = shutil.which("ngspice") is not None
_HAS_SPECTRE = shutil.which("spectre") is not None


def _copy_project(tmp_path: Path) -> Path:
    proj = tmp_path / "ota_full_flow"
    shutil.copytree(_EXAMPLE, proj, ignore=shutil.ignore_patterns("store", "__pycache__", "*.pyc"))
    cfg_path = proj / "project.toml"
    text = cfg_path.read_text(encoding="utf-8")
    text = text.replace('path = "store"', f'path = "{(tmp_path / "store").as_posix()}"')
    text = text.replace(
        'slots_dir = "~/.averif/slots"',
        f'slots_dir = "{(tmp_path / "slots").as_posix()}"',
    )
    cfg_path.write_text(text, encoding="utf-8")
    return proj


def _check_map(scorecard: dict) -> dict[str, dict]:
    return {item["id"]: item for item in scorecard["checks"]}


# ------------------------------------------------------------------ Layer 1: license-free


def test_ota_full_flow_plan_and_routing(tmp_path: Path):
    proj = _copy_project(tmp_path)
    loaded = LoadedProject(proj)

    smoke = loaded.plan("ota_5t", profile="smoke")
    assert smoke.check_ids == ["P1", "OP1", "G1"]

    opt = loaded.plan("ota_5t", profile="opt")
    assert opt.check_ids == ["P1", "OP1", "G1", "B1", "N1", "PS1", "CM1", "SR1", "TS1", "DC1"]
    assert all(opt.simulator_for(cid) == "ngspice" for cid in opt.check_ids)

    signoff = loaded.plan("ota_5t", profile="signoff")
    assert signoff.check_ids == [
        "P1",
        "OP1",
        "G1",
        "B1",
        "N1",
        "PS1",
        "CM1",
        "SR1",
        "TS1",
        "DC1",
        "O1",
        "D1",
        "PM1",
    ]
    assert signoff.simulator_for("PM1") == "spectre"
    assert signoff.simulator_for("O1") == "ngspice"

    wide = loaded.plan("ota_5t_wide", profile="smoke")
    assert wide.design.based_on == "ota_5t"
    assert wide.check_ids == ["P1", "OP1", "G1"]


def test_ota_full_flow_renders_valid_spectre_decks_for_all_analyses(tmp_path: Path):
    proj = _copy_project(tmp_path)
    loaded = LoadedProject(proj)
    design = loaded.plan("ota_5t", profile="smoke").design
    adapter = create_adapter("spectre", loaded.config, store_root=loaded.config.store_path)

    cases = [
        ("dcop", ("role:supply",), "tt", None, None, "dcOp dc "),
        ("ac", ("role:output", "role:input_p", "role:input_n"), "tt", None, None, "ac ac start=1 stop=1G dec=20"),
        ("noise", ("onoise_spectrum",), "tt", None, None, "noise start=10 stop=100e6 dec=20 iprobe=Vip"),
        ("dc_xfer", ("role:output",), "tt", None, None, "dc_xfer dc dev=Vip param=dc start=0.80 stop=1.00 step=2m"),
        ("ac_psrr", ("role:output", "role:vdd_node"), "tt", None, None, "ac ac start=1 stop=1G dec=20"),
        ("ac_cm", ("role:output",), "tt", None, None, "ac ac start=1 stop=1G dec=20"),
        ("tran", ("role:input_p", "role:output"), "ss", None, None, "tran tran stop=400n"),
        ("stb", ("role:feedback_probe",), "ff", None, None, "stb stb start=1 stop=1G dec=20 probe=iprobe0"),
        ("dcop", ("role:output",), "mc", 3, "mismatch", "variations=mismatch"),
        ("dcop", ("role:output",), "mc", 2, "all", "variations=all"),
    ]

    for analysis, save, corner, mc, variations, expected_stmt in cases:
        _tb_key, tb_path = design.testbench_for(analysis)
        resolved = {tok: design.resolve_role(tok) for tok in save}
        rendered = adapter.render(
            SimRequest(
                analysis=analysis,
                testbench=tb_path,
                netlist=design.netlist,
                corner_file=loaded.config.corner_file(corner, "spectre"),
                params=dict(design.parameters),
                save=save,
                resolved=resolved,
                corner=corner,
                mc=mc,
                mc_variations=variations,
                analysis_template=design.analysis_template(analysis),
                temperature=design.parameters["temperature"],
            )
        )
        assert rendered.filename == "top.scs"
        assert "simulator lang=spectre" in rendered.text
        assert "reltol=1e-5" in rendered.text
        assert "rawfmt=psfbin" in rendered.text
        assert expected_stmt in rendered.text
        if mc is not None:
            assert f"firstrun={mc}" in rendered.text


def test_ota_full_flow_renders_valid_ngspice_decks_and_rejects_stb(tmp_path: Path):
    proj = _copy_project(tmp_path)
    loaded = LoadedProject(proj)
    design = loaded.plan("ota_5t", profile="smoke").design
    adapter = create_adapter("ngspice", loaded.config, store_root=loaded.config.store_path)

    for analysis, save, corner, mc, expected in [
        ("dcop", ("role:supply",), "tt", None, ".op"),
        ("ac", ("role:output",), "tt", None, ".ac dec 20 1 1G"),
        ("noise", ("onoise_spectrum",), "tt", None, "setplot noise1"),
        ("dc_xfer", ("role:output",), "tt", None, ".dc Vip 0.80 1.00 2m"),
        ("tran", ("role:output",), "ss", None, ".tran 1n 400n"),
        ("dcop", ("role:output",), "mc", 4, ".option seed="),
    ]:
        _tb_key, tb_path = design.testbench_for(analysis)
        resolved = {tok: design.resolve_role(tok) for tok in save}
        rendered = adapter.render(
            SimRequest(
                analysis=analysis,
                testbench=tb_path,
                netlist=design.netlist,
                corner_file=loaded.config.corner_file(corner, "ngspice"),
                params=dict(design.parameters),
                save=save,
                resolved=resolved,
                corner=corner,
                mc=mc,
                mc_variations="mismatch" if mc is not None else None,
                analysis_template=design.analysis_template(analysis),
                temperature=design.parameters["temperature"],
            )
        )
        assert ".option abstol=1e-12 reltol=1e-4" in rendered.text
        assert expected in rendered.text

    _tb_key, stb_tb = design.testbench_for("stb")
    with pytest.raises(RuntimeError, match="Spectre deck"):
        adapter.render(
            SimRequest(
                analysis="stb",
                testbench=stb_tb,
                netlist=design.netlist,
                corner_file=loaded.config.corner_file("tt", "ngspice"),
                params=dict(design.parameters),
                save=("role:feedback_probe",),
                resolved={"role:feedback_probe": "iprobe0"},
                corner="tt",
                analysis_template=design.analysis_template("stb"),
            )
        )


def test_ota_full_flow_rnl_warns_gracefully_when_missing(tmp_path: Path, monkeypatch):
    from averif.schematic import find_rnl, render_rnl_schematics

    dut = _EXAMPLE / "dut" / "dut.cir"
    assert "@RNL" in dut.read_text(encoding="utf-8")

    # Missing rnl binary -> UserWarning + empty list (never fails the flow)
    monkeypatch.setattr("averif.schematic.find_rnl", lambda: None)
    with pytest.warns(UserWarning, match="rnl CLI not found"):
        sheets = render_rnl_schematics(dut, tmp_path / "assets_missing")
    assert sheets == []

    # When rnl IS available on this machine, verify it renders a clean SVG
    monkeypatch.undo()
    if find_rnl() is not None:
        sheets_ok = render_rnl_schematics(dut, tmp_path / "assets_ok")
        assert len(sheets_ok) == 1
        svg_path = tmp_path / "assets_ok" / "schematic.svg"
        assert svg_path.is_file() and svg_path.stat().st_size > 500


# ------------------------------------------------------------------ Layer 2: real ngspice full flow


@pytest.mark.ngspice
@pytest.mark.skipif(not _HAS_NGSPICE, reason="ngspice binary not on PATH")
def test_full_flow_end_to_end_ngspice(tmp_path: Path, monkeypatch, capsys):
    proj = _copy_project(tmp_path)
    monkeypatch.chdir(proj)

    # 1. Discovery & dry-run plan
    assert cli.main(["list", "designs"]) == 0
    out = capsys.readouterr().out
    assert "ota_5t" in out and "ota_5t_wide" in out

    assert cli.main(["plan", "ota_5t", "--profile", "smoke"]) == 0
    capsys.readouterr()

    # 2. Smoke run + keep
    assert cli.main(["run", "ota_5t", "--profile", "smoke", "--sim", "ngspice"]) == 0
    assert cli.main(["keep", "--as", "smoke_ok"]) == 0
    capsys.readouterr()

    # 3. Ad-hoc `averif sim` (operating point + cache hit on repeat)
    sim1 = averif.simulate("dcop", root=proj, design="ota_5t", corner="ss", simulator="ngspice")
    assert sim1.op is not None
    assert sim1.cached is False
    sim2 = averif.simulate("dcop", root=proj, design="ota_5t", corner="ss", simulator="ngspice")
    assert sim2.cached is True
    assert sim2.sim_hash == sim1.sim_hash

    # 4. Opt profile (all portable .cir analyses: DC, AC, noise, PSRR, CMRR, tran, dc_xfer)
    assert cli.main(["run", "ota_5t", "--profile", "opt", "--sim", "ngspice", "--as", "ng_opt"]) == 0
    capsys.readouterr()

    # Rerun opt via Python API: 100% cache hit (zero new sims started)
    opt_rerun = averif.run("ota_5t", root=proj, profile="opt", simulator="ngspice")
    assert opt_rerun.exit_code == 0
    assert opt_rerun.verdict == "PASS"
    assert count_events(opt_rerun.invocation / "events.jsonl", "started") == 0
    assert count_events(opt_rerun.invocation / "events.jsonl", "cached") > 0
    opt_checks = _check_map(opt_rerun.scorecard)
    for cid in ("P1", "OP1", "G1", "B1", "N1", "PS1", "CM1", "SR1", "TS1"):
        assert opt_checks[cid]["status"] == "PASS", f"{cid}: {opt_checks[cid]}"
    assert opt_checks["DC1"]["status"] == "INFO"
    assert opt_checks["DC1"]["value"] > 1.0

    # 5. Sweep (preserves base ibias=20u and base --set cload=2p; single invocation timer)
    sw = averif.sweep(
        "ota_5t",
        root=proj,
        varies=["ibias=10u:30u:3"],
        profile="smoke",
        sets={"cload": "2p"},
        simulator="ngspice",
    )
    assert len(sw.scorecard["sensitivity"]) == 3
    assert sw.scorecard["design"]["parameters"]["ibias"] == pytest.approx(20e-6)
    assert sw.scorecard["provenance"]["filter"]["set"] == {"cload": 2e-12}
    assert count_events(sw.invocation / "events.jsonl", "invocation_started") == 1
    assert count_events(sw.invocation / "events.jsonl", "invocation_finished") == 1

    # 6. Multi-design variant + compare
    assert cli.main(["run", "ota_5t_wide", "--profile", "opt", "--sim", "ngspice", "--as", "ng_wide"]) == 0
    assert cli.main(["compare", "ng_opt", "ng_wide"]) == 0
    cmp_out = capsys.readouterr().out
    assert "ota_5t_wide" in cmp_out

    # 7. Signoff (adds MC offset bisection O1, ctx.need delay D1 + figure/analytic, Spectre stb PM1)
    code_sig = cli.main(["run", "ota_5t", "--profile", "signoff", "--sim", "ngspice", "--as", "ng_signoff"])
    capsys.readouterr()
    assert code_sig == 2  # PM1 (.scs) is honestly NOT_EVALUATED under ngspice
    sig_inv = averif.runner.resolve_invocation("ng_signoff", store=tmp_path / "store")
    sig_card = load_scorecard(sig_inv)
    assert scorecard_engine(sig_card) == "ngspice"
    sig_checks = _check_map(sig_card)
    assert sig_checks["O1"]["status"] == "PASS"
    assert 1e-3 < sig_checks["O1"]["value"] < 20e-3  # realistic mismatch spread
    assert sig_checks["D1"]["status"] == "PASS"
    assert sig_checks["PM1"]["status"] == "NOT_EVALUATED"
    assert (sig_inv / "devices.md").is_file()
    assert "XM1" in (sig_inv / "devices.md").read_text(encoding="utf-8")
    assert list((sig_inv / "assets").glob("D1_*.png")), "expected custom @figure PNG for D1"

    # 8. `averif why` explains PM1 cleanly
    assert cli.main(["why", "PM1", "ng_signoff"]) == 0
    why_out = capsys.readouterr().out
    assert "Spectre deck" in why_out

    # 9. `check --from` (zero new sims, preserves ngspice engine) + `report` + `publish` + `cache gc`
    assert cli.main(["check", "--from", "ng_opt"]) == 0
    assert cli.main(["report", "ng_signoff"]) == 0
    assert cli.main(["publish", "ng_opt"]) == 0
    assert (proj / "reports" / "ng_opt" / "scorecard.md").is_file()
    assert cli.main(["cache", "gc", "--keep-days", "30"]) == 0


# ------------------------------------------------------------------ Layer 3: real Spectre & correlation


@pytest.mark.spectre
@pytest.mark.skipif(not _HAS_SPECTRE, reason="spectre not available")
def test_full_flow_end_to_end_spectre(tmp_path: Path, monkeypatch, capsys):
    proj = _copy_project(tmp_path)
    monkeypatch.chdir(proj)

    # Full signoff on Spectre (PM1 stb/iprobe and O1 MC included).
    code = cli.main(["run", "ota_5t", "--profile", "signoff", "--sim", "spectre", "--as", "sp_signoff"])
    capsys.readouterr()
    assert code == 0

    sig_inv = averif.runner.resolve_invocation("sp_signoff", store=tmp_path / "store")
    card = load_scorecard(sig_inv)
    assert scorecard_engine(card) == "spectre"
    assert card["verdict"] == "PASS"
    checks = _check_map(card)
    for cid in ("P1", "OP1", "G1", "B1", "N1", "PS1", "CM1", "SR1", "TS1", "O1", "D1", "PM1"):
        assert checks[cid]["status"] == "PASS", f"{cid}: {checks[cid]}"
    assert checks["PM1"]["value"] >= 60.0
    assert checks["DC1"]["status"] == "INFO"

    # Ad-hoc sim + cache hit, sweep, check --from (zero new sims), report, publish
    s1 = averif.simulate("dcop", root=proj, design="ota_5t", corner="tt", simulator="spectre")
    s2 = averif.simulate("dcop", root=proj, design="ota_5t", corner="tt", simulator="spectre")
    assert s1.op is not None and s2.cached is True

    sw = averif.sweep(
        "ota_5t",
        root=proj,
        varies=["ibias=10u:30u:3"],
        profile="smoke",
        simulator="spectre",
    )
    assert len(sw.scorecard["sensitivity"]) == 3
    assert cli.main(["check", "--from", "sp_signoff"]) == 0
    assert cli.main(["report", "sp_signoff"]) == 0
    assert cli.main(["publish", "sp_signoff"]) == 0
    assert (proj / "reports" / "sp_signoff" / "scorecard.md").is_file()


@pytest.mark.ngspice
@pytest.mark.spectre
@pytest.mark.skipif(
    not (_HAS_NGSPICE and _HAS_SPECTRE),
    reason="requires both ngspice and spectre",
)
def test_dual_engine_ngspice_vs_spectre_correlation(tmp_path: Path, monkeypatch):
    proj = _copy_project(tmp_path)
    monkeypatch.chdir(proj)

    ng = averif.run("ota_5t", root=proj, profile="opt", simulator="ngspice", as_label="ng_opt")
    sp = averif.run("ota_5t", root=proj, profile="opt", simulator="spectre", as_label="sp_opt")
    assert ng.exit_code == 0 and sp.exit_code == 0

    ng_c = _check_map(ng.scorecard)
    sp_c = _check_map(sp.scorecard)

    # Identical Level-1 MOS equations -> tight numerical agreement across engines.
    assert ng_c["P1"]["value"] == pytest.approx(sp_c["P1"]["value"], rel=0.05)
    assert ng_c["OP1"]["value"] == pytest.approx(sp_c["OP1"]["value"], rel=0.05)
    assert abs(ng_c["G1"]["value"] - sp_c["G1"]["value"]) < 1.5  # dB
    assert ng_c["B1"]["value"] == pytest.approx(sp_c["B1"]["value"], rel=0.10)
    assert abs(ng_c["PS1"]["value"] - sp_c["PS1"]["value"]) < 3.0  # dB
    assert ng_c["SR1"]["value"] == pytest.approx(sp_c["SR1"]["value"], rel=0.15)
    assert ng_c["DC1"]["value"] == pytest.approx(sp_c["DC1"]["value"], rel=0.05)

    assert cli.main(["compare", "ng_opt", "sp_opt"]) == 0
