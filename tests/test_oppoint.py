"""Tests for unified device operating points (OpPoint, ngspice show, Spectre dcOpInfo, lib.min_saturation_margin)."""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest

from averif import DeviceOp, OpPoint, lib
from averif.cli import main
from averif.init import init_project
from averif.measure import Invalid
from averif.oppoint import format_device_table, oppoint_from_dict
from averif.sim.ngspice import parse_ngspice_show
from averif.sim.psf import find_analysis_files, read_psf_oppoint
from averif.sim.spectre import SpectreSimulator
from averif.testing import SyntheticContext

_NGSPICE_L1_SHOW = """\
 Mos1: Level 1 MOSfet model with Meyer capacitance model
     device             m.xdut.m4             m.xdut.m1             m.xdut.m5
      model                   pch                   nch                   nch
         id           4.93325e-06           4.93325e-06           9.86649e-06
        vgs               0.62292              0.590945              0.651515
        vds               0.62292              0.868024              0.309055
        vbs                    -0             -0.309055                     0
        von                 -0.45                  0.45                  0.45
      vdsat              -0.17292              0.140945              0.201515
         gm            5.7058e-05           7.00025e-05           9.79231e-05
        gds           2.39212e-07           1.90708e-07            3.8984e-07
        gmb                     0                     0                     0
"""

_NGSPICE_PSP_SHOW = """\
 PSP103VA: A simulator independent device loaded with OSDI
     device n.xdut.xm4.nsg13_lv_p n.xdut.xm2.nsg13_lv_n
      model xdut.xm4:sg13g2_lv_pm xdut.xm2:sg13g2_lv_nm
      ctype                    -1                     1
        ids           9.29407e-06           9.29409e-06
        vds              0.467026               0.49139
        vgs              0.467025              0.358416
        vth              0.364337              0.303259
        vgt              0.102688             0.0551575
       vdss              0.151519              0.132165
         gm           0.000126615           0.000154405
        gmb           2.37866e-05           1.73758e-05
        gds           1.53084e-06           7.06125e-06
"""

_SPECTRE_PSFASCII_INFO = """\
HEADER
"PSFversion" "1.00"
TYPE
"bsim4" STRUCT( "ids" FLOAT DOUBLE "vgs" FLOAT DOUBLE "vds" FLOAT DOUBLE "vth" FLOAT DOUBLE "vdsat" FLOAT DOUBLE "gm" FLOAT DOUBLE "gds" FLOAT DOUBLE "region" INT LONG )
VALUE
"xdut.m1" "bsim4" (
"ids" 5.0e-6
"vgs" 0.60
"vds" 0.85
"vth" 0.45
"vdsat" 0.15
"gm" 7.0e-5
"gds" 2.0e-7
"region" 2
)
"xdut.m5" "bsim4" (
"ids" 1.0e-5
"vgs" 0.65
"vds" 0.10
"vth" 0.45
"vdsat" 0.20
"gm" 9.0e-5
"gds" 5.0e-6
"region" 1
)
END
"""


def test_parse_ngspice_level1_show():
    op = parse_ngspice_show(_NGSPICE_L1_SHOW)
    assert [d.name for d in op.mos()] == ["xdut.m1", "xdut.m4", "xdut.m5"]
    m4 = op["M4"]
    assert m4.device_type == "pmos"
    assert m4.vth == pytest.approx(0.45)
    assert m4.vdsat == pytest.approx(0.17292)
    assert m4.vds_margin == pytest.approx(0.45, abs=1e-4)
    assert m4.region == "SAT"
    assert m4.is_saturated is True

    m5 = op["m5"]
    assert m5.device_type == "nmos"
    assert m5.gm_id == pytest.approx(97.9231e-6 / 9.86649e-6, rel=1e-4)
    worst_name, worst_margin = op.min_vds_margin()
    assert worst_name == "xdut.m5"
    assert worst_margin == pytest.approx(0.309055 - 0.201515, abs=1e-5)

    table = format_device_table(op)
    assert "xdut.m1" in table and "xdut.m5" in table and "SAT" in table


def test_parse_ngspice_psp103_osdi_show():
    op = parse_ngspice_show(_NGSPICE_PSP_SHOW)
    assert len(op.mos()) == 2
    # Supports both XM4 and M4 lookup!
    xm4 = op["XM4"]
    assert op["M4"] == xm4
    assert xm4.device_type == "pmos"
    assert xm4.vov == pytest.approx(0.102688)
    assert xm4.vds_margin == pytest.approx(0.467026 - 0.151519, abs=1e-6)
    assert xm4.region == "SAT"

    xm2 = op["M2"]
    assert xm2.device_type == "nmos"
    assert xm2.gm_id == pytest.approx(0.000154405 / 9.29409e-6, rel=1e-4)


def test_spectre_psfascii_dcopinfo_and_file_discovery(tmp_path: Path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "dcOp.dc").write_text("HEADER\nEND\n", encoding="utf-8")
    info_path = raw / "dcOpInfo.info"
    info_path.write_text(_SPECTRE_PSFASCII_INFO, encoding="utf-8")

    files = find_analysis_files(raw)
    assert files["dc"] == raw / "dcOp.dc"
    assert files["oppoint"] == info_path

    parsed = read_psf_oppoint(info_path)
    assert "xdut.m1" in parsed and "xdut.m5" in parsed

    sim = SpectreSimulator()
    op = sim.oppoint(raw)
    assert op is not None
    assert op["M1"].region == "SAT"
    assert op["M1"].vds_margin == pytest.approx(0.70)
    assert op["M5"].region == "TRIODE"
    assert op["M5"].vds_margin == pytest.approx(-0.10)


def test_min_saturation_margin_synthetic():
    waves = {"v(out)": (np.array([0.0]), np.array([0.9]))}
    sat_op = oppoint_from_dict(
        {
            "xdut.m1": {"model": "nch", "id": 5e-6, "vgs": 0.6, "vth": 0.45, "vds": 0.8, "vdsat": 0.15, "gm": 7e-5, "gds": 2e-7},
            "xdut.m5": {"model": "nch", "id": 10e-6, "vgs": 0.65, "vth": 0.45, "vds": 0.28, "vdsat": 0.20, "gm": 9e-5, "gds": 4e-7},
        }
    )
    ctx = SyntheticContext(waves=waves, oppoint=sat_op)
    margin = lib.min_saturation_margin(ctx)
    assert margin == pytest.approx(0.08)

    cutoff_op = OpPoint(
        [
            DeviceOp(
                name="xdut.m1",
                raw_name="m.xdut.m1",
                model="nch",
                device_type="nmos",
                id=0.0,
                vgs=0.1,
                vds=0.5,
                vbs=0.0,
                vth=0.45,
                vdsat=0.0,
                gm=0.0,
                gds=0.0,
            )
        ]
    )
    ctx_off = SyntheticContext(waves=waves, oppoint=cutoff_op)
    result = lib.min_saturation_margin(ctx_off)
    assert isinstance(result, Invalid)
    assert "cutoff" in result.reason


@pytest.mark.ngspice
def test_ota_sim_devices_cli_on_ngspice(tmp_path: Path, monkeypatch, capsys):
    if shutil.which("ngspice") is None:
        pytest.skip("ngspice is not on PATH")
    dest = init_project(tmp_path / "amp", "ota")
    monkeypatch.chdir(dest)
    assert main(["sim", "--analysis", "dcop", "--devices"]) == 0
    out = capsys.readouterr().out
    assert "devices" in out
    assert "xdut.m1" in out
    assert "xdut.m5" in out
    assert "SAT" in out
    # Natural sort order: m1 appears before m5.
    assert out.index("xdut.m1") < out.index("xdut.m5")


def test_infer_mos_type_spectre_mos1_enum():
    from averif.oppoint import canonical_device_name, normalize_mos_op

    # Spectre mos1 emits type=0 for NMOS and type=1 for PMOS, plus model property.
    pmos = normalize_mos_op(
        "Xdut.M3",
        "pch",
        {"ids": -4.9e-6, "vgs": -0.62, "vds": -0.62, "vth": -0.45, "vdsat": -0.17, "gm": 5.7e-5, "gds": 2.4e-7, "type": 1.0, "region": 2.0},
    )
    nmos = normalize_mos_op(
        "Xdut.M1",
        "nch",
        {"ids": 4.9e-6, "vgs": 0.59, "vds": 0.87, "vth": 0.45, "vdsat": 0.14, "gm": 7.0e-5, "gds": 1.9e-7, "type": 0.0, "region": 2.0},
    )
    assert pmos is not None and pmos.device_type == "pmos" and pmos.region == "SAT"
    assert nmos is not None and nmos.device_type == "nmos" and nmos.region == "SAT"
    assert canonical_device_name("Xota.XM1.N1") == "Xota.XM1"
    assert canonical_device_name("Xota.XM3.P1") == "Xota.XM3"
    assert canonical_device_name("xota.xm5.m1") == "xota.xm5"


def test_infer_mos_type_ignores_unset_ctype_on_wrapped_cards():
    from averif.oppoint import normalize_mos_op

    # Spectre BSIM leaves ctype at 2**31-1. The card name and Vth carry polarity.
    pmos = normalize_mos_op(
        "Xota.XM3",
        "Xota.XM3.p_12_main",
        {
            "ids": -4.9e-6,
            "vgs": -0.31,
            "vds": -0.31,
            "vth": -0.27,
            "vdsat": -0.08,
            "gm": 8.6e-5,
            "gds": 7.2e-7,
            "ctype": float(2**31 - 1),
            "region": 2.0,
        },
    )
    nmos = normalize_mos_op(
        "Xota.XM1",
        "Xota.XM1.n_12_main",
        {
            "ids": 4.9e-6,
            "vgs": 0.31,
            "vds": 0.60,
            "vth": 0.32,
            "vdsat": 0.05,
            "gm": 1.2e-4,
            "gds": 1.6e-6,
            "ctype": float(2**31 - 1),
            "region": 3.0,
        },
    )
    assert pmos is not None and pmos.device_type == "pmos"
    assert nmos is not None and nmos.device_type == "nmos"


def test_wave_value_at_parses_si_string():
    from averif.measure import Wave

    w = Wave(np.array([0.0, 1e-9, 2e-9]), np.array([0.0, 1.0, 2.0]))
    assert w.value_at(t="1.5n") == pytest.approx(1.5)


def test_run_store_lookup_safe_while_raw_dir_recreated(tmp_path: Path):
    from averif.store.runs import RunStore

    store = RunStore(tmp_path / "store")
    rec = store.prepare(
        "abc123",
        work_dir=tmp_path / "work",
        deck_name="sim.scs",
        deck_text="// dummy\n",
        inputs={},
        meta={"status": "running"},
    )
    # Simulate another thread calling prepare_work_dir() -> rmtree(raw) while status=="running".
    shutil.rmtree(rec.raw_dir)
    assert store.lookup("abc123") is None
    assert rec.has_raw() is False


@pytest.mark.spectre
def test_ota_template_oppoint_and_tian_on_spectre(tmp_path: Path, monkeypatch, capsys):
    import os

    if shutil.which("spectre") is None:
        pytest.skip("spectre unavailable")
    dest = init_project(tmp_path / "amp", "ota")
    monkeypatch.chdir(dest)
    assert main(["run", "--sim", "spectre"]) == 0
    out = capsys.readouterr().out
    for cid in ("S1", "S2", "PM1", "OP1", "P1"):
        assert f"{cid} " in out or f"{cid}\t" in out
    assert "verdict PASS" in out

    assert main(["sim", "--analysis", "dcop", "--sim", "spectre", "--devices"]) == 0
    dev_out = capsys.readouterr().out
    assert "Xdut.M1" in dev_out
    assert "nmos" in dev_out
    assert "pmos" in dev_out
    assert "SAT" in dev_out
    assert "CUTOFF" not in dev_out
