"""A project with no [corners] table plans and renders without a model file."""

from __future__ import annotations

from pathlib import Path

import pytest

from averif.config import NOMINAL_CORNER, load_project_config
from averif.errors import PlanError
from averif.planner import LoadedProject
from averif.sim.base import SimRequest
from averif.sim.ngspice import NgspiceSimulator
from averif.sim.spectre import SpectreSimulator


def _write_project(root: Path, *, spec_corners: str = "") -> None:
    (root / "project.toml").write_text(
        '[project]\nname = "plain"\n[simulator]\ndefault = "ngspice"\n[store]\npath = "store"\n',
        encoding="utf-8",
    )
    (root / "dut").mkdir()
    (root / "dut" / "dut.cir").write_text("* rc\n", encoding="utf-8")
    (root / "tb").mkdir()
    (root / "tb" / "ac.cir").write_text("Vin in 0 AC 1\n", encoding="utf-8")
    (root / "analyses").mkdir()
    (root / "analyses" / "ac.cir").write_text(".ac dec 10 1 1Meg\n", encoding="utf-8")
    (root / "design.toml").write_text(
        "\n".join(
            [
                'name = "rc"',
                'netlist = "dut/dut.cir"',
                "[testbenches]",
                'tb = "tb/ac.cir"',
                "[analyses]",
                'ac = "tb"',
                "[roles]",
                'output = "out"',
                'input_p = "in"',
                "[parameters]",
                'r = "1k"',
            ]
        ),
        encoding="utf-8",
    )
    corners_arg = f", corners={spec_corners}" if spec_corners else ""
    (root / "spec.py").write_text(
        "from averif import Spec, gt, lib\n"
        "spec = Spec('plain')\n"
        "spec.check(id='S1', text='gain', measure=lib.dc_gain, "
        "args={'out': 'role:output', 'in_p': 'role:input_p'}, "
        f"limit=gt('1 dB'){corners_arg})\n",
        encoding="utf-8",
    )


def test_omitted_corners_are_nominal(tmp_path: Path):
    _write_project(tmp_path)
    config = load_project_config(tmp_path)
    assert config.corners_default == [NOMINAL_CORNER]
    assert config.corner_file(NOMINAL_CORNER, "ngspice") is None
    plan = LoadedProject(tmp_path).plan("rc")
    assert plan.conditions["S1"][0].corner == NOMINAL_CORNER


def test_unpinned_check_follows_the_requested_corner(tmp_path: Path):
    _write_project(tmp_path)
    (tmp_path / "tt.cir").write_text("* tt\n", encoding="utf-8")
    (tmp_path / "ss.cir").write_text("* ss\n", encoding="utf-8")
    project = tmp_path / "project.toml"
    project.write_text(
        project.read_text(encoding="utf-8")
        + '\n[corners]\ndefault = ["tt"]\nfiles = { tt = "tt.cir", ss = "ss.cir" }\n',
        encoding="utf-8",
    )
    plan = LoadedProject(tmp_path).plan("rc", corner="ss")
    assert [item.corner for item in plan.conditions["S1"]] == ["ss"]


def test_pinned_check_still_filters_to_its_own_corners(tmp_path: Path):
    _write_project(tmp_path, spec_corners='["tt"]')
    (tmp_path / "tt.cir").write_text("* tt\n", encoding="utf-8")
    (tmp_path / "ss.cir").write_text("* ss\n", encoding="utf-8")
    project = tmp_path / "project.toml"
    project.write_text(
        project.read_text(encoding="utf-8")
        + '\n[corners]\ndefault = ["tt"]\nfiles = { tt = "tt.cir", ss = "ss.cir" }\n',
        encoding="utf-8",
    )
    assert LoadedProject(tmp_path).plan("rc", corner="tt").conditions["S1"][0].corner == "tt"
    with pytest.raises(PlanError, match="no conditions after filtering"):
        LoadedProject(tmp_path).plan("rc", corner="ss")


def test_named_corner_still_requires_a_file(tmp_path: Path):
    _write_project(tmp_path, spec_corners='["tt"]')
    with pytest.raises(PlanError, match="unknown corner 'tt'"):
        LoadedProject(tmp_path).plan("rc")


def test_render_skips_corner_include(tmp_path: Path):
    tb = tmp_path / "tb.cir"
    dut = tmp_path / "dut.cir"
    tb.write_text("* tb\n", encoding="utf-8")
    dut.write_text("* dut\n", encoding="utf-8")
    ac = tmp_path / "ac.cir"
    ac.write_text(".ac dec 10 1 1G\n", encoding="utf-8")
    request = SimRequest(
        analysis="ac",
        testbench=tb,
        netlist=dut,
        corner_file=None,
        params={"r": 1e3},
        save=("out",),
        resolved={"out": "out"},
        corner=NOMINAL_CORNER,
        analysis_template=ac,
    )
    ng = NgspiceSimulator().render(request)
    sp = SpectreSimulator().render(request)
    ng_includes = [line for line in ng.text.splitlines() if ".include" in line.lower()]
    sp_includes = [line for line in sp.text.splitlines() if line.strip().startswith("include ")]
    assert ng_includes == [f'.include "{dut.resolve()}"']
    assert sp_includes == []
    assert f'.include "{dut.resolve()}"' in sp.text
    assert None not in ng.seed_files
    assert None not in sp.seed_files
