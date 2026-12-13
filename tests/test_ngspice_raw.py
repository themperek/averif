"""Unit tests for ngspice .raw parsing and adapter rendering (no ngspice required)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from averif.sim.base import SimRequest
from averif.sim.ngspice import NgspiceSimulator, _aliases, _save_expr
from averif.sim.raw import read_raw


def _write_binary_raw(path: Path, *, complex_: bool = False) -> None:
    if complex_:
        header = "\n".join(
            [
                "Title: test",
                "Date: today",
                "Plotname: AC Analysis",
                "Flags: complex",
                "No. Variables: 3",
                "No. Points: 2",
                "Variables:",
                "\t0\tfrequency\tfrequency",
                "\t1\tv(out)\tvoltage",
                "\t2\tv(inp)\tvoltage",
                "Binary:",
                "",
            ]
        )
        # Two points: f=1 and f=10; out=10+0j and 5+0j; inp=1+0j
        values = np.array(
            [
                [1.0, 0.0, 10.0, 0.0, 1.0, 0.0],
                [10.0, 0.0, 5.0, 0.0, 1.0, 0.0],
            ],
            dtype="<f8",
        )
    else:
        header = "\n".join(
            [
                "Title: test",
                "Date: today",
                "Plotname: Operating Point",
                "Flags: real",
                "No. Variables: 2",
                "No. Points: 1",
                "Variables:",
                "\t0\tv(out)\tvoltage",
                "\t1\ti(vdd)\tcurrent",
                "Binary:",
                "",
            ]
        )
        values = np.array([[0.6, -4.0e-5]], dtype="<f8")
    path.write_bytes(header.encode("latin-1") + values.tobytes())


def test_read_raw_operating_point(tmp_path: Path):
    path = tmp_path / "dcop.raw"
    _write_binary_raw(path, complex_=False)
    parsed = read_raw(path)
    assert parsed["x_name"] == "op"
    assert float(parsed["signals"]["i(vdd)"][0]) == pytest.approx(-4.0e-5)


def test_read_raw_ac_complex(tmp_path: Path):
    path = tmp_path / "ac.raw"
    _write_binary_raw(path, complex_=True)
    parsed = read_raw(path)
    assert parsed["x_name"] == "frequency"
    assert list(parsed["x"]) == pytest.approx([1.0, 10.0])
    assert float(parsed["signals"]["v(out)"][0]) == pytest.approx(10.0)
    assert "v(out)" in parsed["phase_deg"]


def test_save_expr_maps_spectre_branch_current():
    assert _save_expr("Vdd:p") == "i(Vdd)"
    assert _save_expr("out") == "v(out)"


def test_aliases_include_i_vdd():
    names = [item.lower() for item in _aliases("Vdd:p")]
    assert "i(vdd)" in names


def test_render_rejects_scs_testbench(tmp_path: Path):
    tb = tmp_path / "tb.scs"
    tb.write_text("iprobe0 (a b) iprobe\n", encoding="utf-8")
    dut = tmp_path / "dut.cir"
    dut.write_text(".subckt x a b\n.ends\n", encoding="utf-8")
    corner = tmp_path / "models.cir"
    corner.write_text("* empty corner\n", encoding="utf-8")
    sim = NgspiceSimulator()
    request = SimRequest(
        analysis="stb",
        testbench=tb,
        netlist=dut,
        corner_file=corner,
        params={"temperature": 27.0},
        save=("role:feedback_probe",),
        resolved={"role:feedback_probe": "iprobe0"},
        corner="tt",
    )
    with pytest.raises(RuntimeError, match="Spectre-native"):
        sim.render(request)


def test_render_rejects_empty_save(tmp_path: Path):
    tb = tmp_path / "tb.cir"
    tb.write_text("Vdd vdd 0 1.2\n", encoding="utf-8")
    dut = tmp_path / "dut.cir"
    dut.write_text(".subckt x a\n.ends\n", encoding="utf-8")
    corner = tmp_path / "models.cir"
    corner.write_text("* corner\n", encoding="utf-8")
    sim = NgspiceSimulator()
    request = SimRequest(
        analysis="ac",
        testbench=tb,
        netlist=dut,
        corner_file=corner,
        params={"temperature": 27.0, "vcm": 0.6},
        save=(),
        resolved={},
        corner="tt",
    )
    with pytest.raises(RuntimeError, match="save=\\[\\.\\.\\.\\]"):
        sim.render(request)


def test_render_save_star_emits_all(tmp_path: Path):
    tb = tmp_path / "tb.cir"
    tb.write_text("Vdd vdd 0 1.2\n", encoding="utf-8")
    dut = tmp_path / "dut.cir"
    dut.write_text(".subckt x a\n.ends\n", encoding="utf-8")
    corner = tmp_path / "models.cir"
    corner.write_text("* corner\n", encoding="utf-8")
    sim = NgspiceSimulator()
    request = SimRequest(
        analysis="ac",
        testbench=tb,
        netlist=dut,
        corner_file=corner,
        params={"temperature": 27.0, "vcm": 0.6},
        save=("*",),
        resolved={},
        corner="tt",
    )
    rendered = sim.render(request)
    assert ".save all" in rendered.text


def test_render_emits_top_cir_and_pre_osdi(tmp_path: Path):
    tb = tmp_path / "tb.cir"
    tb.write_text("Vdd vdd 0 {vdd}\n", encoding="utf-8")
    dut = tmp_path / "dut.cir"
    dut.write_text(".subckt ota a b\n.ends\n", encoding="utf-8")
    models = tmp_path / "models"
    models.mkdir()
    lib = models / "cornerMOSlv.lib"
    lib.write_text("* stub lib\n.LIB mos_tt\n.endl mos_tt\n", encoding="utf-8")
    corner = tmp_path / "models.cir"
    corner.write_text(".lib 'cornerMOSlv.lib' mos_tt\n", encoding="utf-8")
    osdi = tmp_path / "osdi"
    osdi.mkdir()
    (osdi / "psp103.osdi").write_bytes(b"osdi")
    (osdi / "psp103_nqs.osdi").write_bytes(b"osdi")
    analysis = tmp_path / "analyses"
    analysis.mkdir()
    ac = analysis / "ac.cir"
    ac.write_text(".ac dec 10 1 1G\n", encoding="utf-8")

    sim = NgspiceSimulator()
    request = SimRequest(
        analysis="ac",
        testbench=tb,
        netlist=dut,
        corner_file=corner,
        params={"vdd": 1.2, "temperature": 27.0, "vcm": 0.6},
        save=("role:output", "role:supply"),
        resolved={"role:output": "out", "role:supply": "Vdd:p"},
        corner="tt",
        analysis_template=ac,
    )
    rendered = sim.render(request)
    assert rendered.filename == "top.cir"
    assert "pre_osdi" in rendered.text
    assert "set num_threads=1" in rendered.text
    assert ".ac dec 10 1 1G" in rendered.text
    assert "i(Vdd)" in rendered.text or "i(vdd)" in rendered.text.lower()
    assert ".save all" not in rendered.text
    assert str(lib.resolve()) in rendered.text
