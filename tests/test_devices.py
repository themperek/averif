"""MOS table from a substituted design netlist."""

from __future__ import annotations

from pathlib import Path

from averif.devices import render_devices


def test_devices_table_parses_spice_and_spectre_and_substitutes(tmp_path: Path):
    netlist = tmp_path / "dut.cir"
    netlist.write_text(
        "\n".join(
            [
                "* devices",
                ".subckt column in out vss",
                "XM1 out in vss vss sg13_lv_nmos w={w_m1} l={l_m1} m=2 mf=1 ad=1.2f as=1.2f pd=2.4u ps=2.4u",
                "+ nf=1",
                "Rload out vss 10k",
                "XI0 in out amp",
                ".ends",
                "Mtop (out in vss vss) nmos w=1u l=0.18u",
                "",
            ]
        ),
        encoding="utf-8",
    )
    text = render_devices(
        netlist,
        {"w_m1": 4e-6, "l_m1": 0.5e-6},
        design_name="column",
    )
    assert "## column" in text
    assert "`XM1`" in text
    assert "`sg13_lv_nmos`" in text
    assert "4u" in text
    assert "500n" in text
    assert "| 2 |" in text or "| 2 |" in text.replace(" ", "")
    assert "1.2f" in text
    assert "`XI0`" not in text
    assert "Rload" not in text
    assert "## Top" in text
    assert "`Mtop`" in text
    assert "180n" in text
    assert "m²" in text
