"""averif init copies a plan-ready project."""

from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest

from averif import lib
from averif.cli import main
from averif.errors import AverifError
from averif.explore import simulate
from averif.init import init_project
from averif.planner import LoadedProject
from averif.testing import SyntheticContext


def test_init_rc_and_ota_plan(tmp_path: Path):
    rc = init_project(tmp_path / "hello", "rc")
    ota = init_project(tmp_path / "amp", "ota")
    assert (rc / "project.toml").read_text(encoding="utf-8").startswith('[project]\nname = "hello"')
    assert (rc / "design.toml").read_text(encoding="utf-8").startswith('name = "hello"')
    assert (rc / ".gitignore").is_file()
    assert "store/" in (rc / ".gitignore").read_text(encoding="utf-8")
    assert "corners" not in (rc / "project.toml").read_text(encoding="utf-8")
    assert LoadedProject(rc).plan(None).conditions["B1"][0].corner == "nominal"
    plan = LoadedProject(ota).plan(None)
    assert (ota / "design.toml").read_text(encoding="utf-8").startswith('name = "amp"')
    assert (ota / ".gitignore").is_file()
    assert (ota / "measures.py").is_file()
    assert (ota / "tests" / "test_measures.py").is_file()
    assert set(plan.conditions) == {"S1", "S2", "PM1", "OP1", "P1"}
    dut_text = (ota / "dut" / "dut.cir").read_text(encoding="utf-8")
    assert "level=1" in dut_text
    assert "@RNL" in dut_text


def test_init_refuses_an_existing_directory(tmp_path: Path):
    dest = tmp_path / "hello"
    dest.mkdir()
    with pytest.raises(AverifError, match="already exists"):
        init_project(dest, "rc")


def test_cli_init_refuses_existing(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "hello").mkdir()
    assert main(["init", "hello"]) == 3


def test_cli_init_hello_and_amp_ota_from_empty_dir(tmp_path: Path, monkeypatch):
    """The README first-run commands, exactly as a new user types them.

    Simulator-free (runs in the ``unit`` session): ``averif init hello``
    defaults to the rc template and ``averif init amp --template ota``
    selects ota; both must produce plan-ready projects.
    """
    monkeypatch.chdir(tmp_path)
    assert main(["init", "hello"]) == 0
    assert main(["init", "amp", "--template", "ota"]) == 0

    hello = tmp_path / "hello"
    amp = tmp_path / "amp"
    assert (hello / "project.toml").read_text(encoding="utf-8").startswith('[project]\nname = "hello"')
    assert (amp / "project.toml").read_text(encoding="utf-8").startswith('[project]\nname = "amp"')
    assert set(LoadedProject(hello).plan(None).conditions) == {"B1"}
    assert set(LoadedProject(amp).plan(None).conditions) == {"S1", "S2", "PM1", "OP1", "P1"}


@pytest.mark.ngspice
def test_rc_template_runs_on_ngspice(tmp_path: Path, monkeypatch):
    if shutil.which("ngspice") is None:
        pytest.skip("ngspice is not on PATH")
    # README flow: `averif init hello && cd hello && averif run`
    monkeypatch.chdir(tmp_path)
    assert main(["init", "hello"]) == 0
    dest = tmp_path / "hello"
    monkeypatch.chdir(dest)
    assert main(["run"]) == 0
    scorecard = (dest / "store" / "latest" / "scorecard.md").read_text(encoding="utf-8")
    assert scorecard.startswith("# Scorecard: hello — **PASS**")


@pytest.mark.ngspice
def test_ota_template_runs_on_ngspice(tmp_path: Path, monkeypatch):
    if shutil.which("ngspice") is None:
        pytest.skip("ngspice is not on PATH")
    # README flow: `averif init amp --template ota && cd amp && averif run`
    monkeypatch.chdir(tmp_path)
    assert main(["init", "amp", "--template", "ota"]) == 0
    dest = tmp_path / "amp"
    monkeypatch.chdir(dest)
    assert main(["run"]) == 0
    scorecard = (dest / "store" / "latest" / "scorecard.md").read_text(encoding="utf-8")
    assert scorecard.startswith("# Scorecard: amp — **PASS**")


@pytest.mark.ngspice
def test_ota_template_inp_is_the_non_inverting_input(tmp_path: Path):
    if shutil.which("ngspice") is None:
        pytest.skip("ngspice is not on PATH")
    dest = init_project(tmp_path / "amp", "ota")
    result = simulate("ac", root=dest, save=["role:output"], simulator="ngspice")
    out = result.waves["role:output"]
    assert out.phase is not None
    assert abs(float(out.phase[0])) < 5.0


@pytest.mark.ngspice
def test_rc_template_bandwidth_matches_the_pole(tmp_path: Path):
    if shutil.which("ngspice") is None:
        pytest.skip("ngspice is not on PATH")
    dest = init_project(tmp_path / "hello", "rc")
    result = simulate("ac", root=dest, save=["role:output"], simulator="ngspice")
    f3 = lib.bandwidth_3db(SyntheticContext(waves={"role:output": result.waves["role:output"]}), "role:output")
    expected = 1.0 / (2.0 * math.pi * 1.0e3 * 159e-9)
    assert abs(float(f3) - expected) / expected < 2e-4
