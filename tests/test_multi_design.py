"""Flat vs designs/<name>/ loading and listing."""

from __future__ import annotations

from pathlib import Path

import pytest

from averif.design import discover_design_tomls, list_designs, load_design
from averif.errors import ConfigError
from averif.testing import load_project_for_test


def _write_mini_project(root: Path, *, multi: bool) -> None:
    (root / "project.toml").write_text(
        '[project]\nname = "mini"\n[simulator]\ndefault = "fake"\n[corners]\ndefault = ["tt"]\n'
        'files = { tt = "tt.cir" }\n[store]\npath = "store"\n',
        encoding="utf-8",
    )
    (root / "tt.cir").write_text("* corner\n", encoding="utf-8")
    (root / "spec.py").write_text(
        "from averif import Spec, gt, lib\n"
        "spec = Spec('mini')\n"
        "spec.check(id='S1', text='gain', measure=lib.dc_gain, "
        "args={'out':'out','in_p':'inp','in_n':'inn'}, limit=gt('1 dB'), corners=['tt'])\n",
        encoding="utf-8",
    )
    dut = root / "dut"
    dut.mkdir()
    (dut / "a.cir").write_text(".subckt a inp inn out vdd vss\n.ends a\n", encoding="utf-8")
    (dut / "b.cir").write_text(".subckt a inp inn out vdd vss\n.ends a\n", encoding="utf-8")
    tb = root / "tb"
    tb.mkdir()
    (tb / "ac.cir").write_text("* tb\n", encoding="utf-8")

    def design_body(name: str, netlist: str, based_on: str | None = None) -> str:
        based = f'based_on = "{based_on}"\n' if based_on else ""
        return (
            f'name = "{name}"\n'
            f'description = "d"\n'
            f'netlist = "{netlist}"\n'
            f"{based}"
            "[testbenches]\ntb = \"tb/ac.cir\"\n"
            "[analyses]\nac = \"tb\"\n"
            "[roles]\noutput = \"out\"\n"
            "[parameters]\nvdd = \"1.2\"\n"
        )

    if multi:
        for folder, name, net, based in [
            ("ref", "ref", "dut/a.cir", None),
            ("var", "var", "dut/b.cir", "ref"),
        ]:
            d = root / "designs" / folder
            d.mkdir(parents=True)
            (d / "design.toml").write_text(design_body(name, net, based), encoding="utf-8")
    else:
        (root / "design.toml").write_text(design_body("solo", "dut/a.cir"), encoding="utf-8")


def test_flat_layout(tmp_path: Path):
    _write_mini_project(tmp_path, multi=False)
    assert [p.name for p in discover_design_tomls(tmp_path)] == ["design.toml"]
    design = load_design(tmp_path, "solo")
    assert design.name == "solo"
    assert design.design_dir == tmp_path.resolve()
    assert design.based_on is None
    assert load_design(tmp_path).name == "solo"


def test_multi_layout(tmp_path: Path):
    _write_mini_project(tmp_path, multi=True)
    rows = list_designs(tmp_path)
    assert [name for name, _, _ in rows] == ["ref", "var"]
    assert rows[1][2] == "ref"
    ref = load_design(tmp_path, "ref")
    var = load_design(tmp_path, "var")
    assert ref.netlist.name == "a.cir"
    assert var.netlist.name == "b.cir"
    assert var.based_on == "ref"
    assert var.root == tmp_path.resolve()
    assert var.design_dir == (tmp_path / "designs" / "var").resolve()
    with pytest.raises(ConfigError, match="multiple designs"):
        load_design(tmp_path)


def test_both_layouts_rejected(tmp_path: Path):
    _write_mini_project(tmp_path, multi=True)
    (tmp_path / "design.toml").write_text(
        'name = "flat"\nnetlist = "dut/a.cir"\n[testbenches]\ntb = "tb/ac.cir"\n'
        '[analyses]\nac = "tb"\n[parameters]\nvdd = "1"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="both design.toml"):
        list_designs(tmp_path)


def test_ota_multi_example():
    project_dir = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    rows = list_designs(project_dir)
    names = [name for name, _, _ in rows]
    assert names == ["ota_5t", "ota_5t_wide"]
    wide = load_design(project_dir, "ota_5t_wide")
    assert wide.based_on == "ota_5t"
    assert wide.netlist.name == "dut_wide.cir"
    loaded = load_project_for_test(project_dir)
    plan = loaded.plan("ota_5t_wide", only=["P1"], corner="tt")
    assert plan.design.name == "ota_5t_wide"
    assert plan.design.netlist.is_file()
