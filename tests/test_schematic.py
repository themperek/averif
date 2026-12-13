"""RNL schematic rendering into scorecard assets/."""

from __future__ import annotations

from pathlib import Path

import pytest

from averif.report import attach_schematic, attach_schematics, build_scorecard, render_markdown
from averif.schematic import find_rnl, render_rnl_schematic, render_rnl_schematics


@pytest.fixture
def comparator_netlist() -> Path:
    root = Path(__file__).resolve().parents[1]
    path = root / "examples" / "ihp_comparator_adv" / "dut" / "dut.cir"
    if not path.is_file():
        pytest.skip("comparator example missing")
    return path


def test_render_rnl_schematic_writes_svg(tmp_path: Path, comparator_netlist: Path):
    if find_rnl() is None:
        pytest.skip("rnl CLI not installed")
    assets = tmp_path / "assets"
    artifact = render_rnl_schematic(comparator_netlist, assets)
    assert artifact is not None
    assert artifact["kind"] == "schematic"
    assert artifact["source"] == "rnl"
    svg = tmp_path / artifact["path"]
    assert svg.is_file()
    text = svg.read_text(encoding="utf-8")
    assert "<svg" in text
    assert "(nothing is drawn)" not in text


def test_missing_rnl_skips_with_warning(tmp_path: Path, comparator_netlist: Path, monkeypatch):
    import averif.schematic as schematic

    monkeypatch.setattr(schematic, "find_rnl", lambda: None)
    assets = tmp_path / "assets"
    with pytest.warns(UserWarning, match="rnl CLI not found"):
        artifact = render_rnl_schematic(comparator_netlist, assets)
    assert artifact is None
    assert not (assets / "schematic.svg").is_file()


def test_scorecard_embeds_schematic_at_top():
    document = build_scorecard(
        invocation="inv",
        project="p",
        design_name="latched_comparator",
        design_hash="h",
        parameters={"vdd": 1.2},
        summarized=[],
        verdict="PASS",
        engine="fake",
        git_commit="abc",
        git_dirty=False,
        n_simulated=0,
    )
    document = attach_schematic(
        document,
        {
            "kind": "schematic",
            "source": "rnl",
            "path": "assets/schematic.svg",
            "caption": "Schematic (dut.cir)",
        },
    )
    md = render_markdown(document)
    assert "## Schematic" in md
    assert "![Schematic (dut.cir)](assets/schematic.svg)" in md
    assert md.index("## Schematic") < md.index("## Simulation Parameters")
    assert md.index("## Schematic") < md.index("## Overview")


def test_pixel_fe_scorecard_embeds_every_drawn_sheet(tmp_path: Path):
    if find_rnl() is None:
        pytest.skip("rnl CLI not installed")
    netlist = Path(__file__).resolve().parents[1] / "examples" / "ihp_pixel_fe" / "dut" / "dut.cir"
    if not netlist.is_file():
        pytest.skip("pixel FE example missing")
    sheets = render_rnl_schematics(netlist, tmp_path / "assets")
    cells = [item["cell"] for item in sheets]
    assert cells == ["pixel_fe", "pre_amp", "comparator", "pixel_trim_dac"]
    for item in sheets:
        svg = tmp_path / item["path"]
        assert svg.is_file()
        assert "(nothing is drawn)" not in svg.read_text(encoding="utf-8")
    document = build_scorecard(
        invocation="inv",
        project="p",
        design_name="pixel_fe",
        design_hash="h",
        parameters={"vdd": 1.2},
        summarized=[],
        verdict="PASS",
        engine="ngspice",
        git_commit="abc",
        git_dirty=False,
        n_simulated=0,
    )
    md = render_markdown(attach_schematics(document, sheets))
    assert "## Schematics" in md
    assert "### pixel_fe" in md
    assert "![pre_amp](assets/schematic_pre_amp.svg)" in md
    assert md.index("pixel_fe") < md.index("pre_amp") < md.index("comparator")
