"""Unit and live tests for the VACASK simulator adapter."""

from __future__ import annotations

import math
import shutil
from pathlib import Path

import numpy as np
import pytest

import averif
from averif import lib
from averif.config import load_project_config
from averif.design import load_design
from averif.doctor import collect_checks, doctor_exit
from averif.planner import route_simulator
from averif.sim import available_simulators, create_adapter
from averif.sim.base import SimRequest
from averif.sim.raw import read_raw
from averif.sim.vacask import (
    VacaskSimulator,
    _sanitize_spice_for_vacask,
    _save_expr,
    parse_vacask_hierarchy_mos,
    parse_vacask_instances,
    probe_vacask,
    resolve_vacask_binary,
    translate_spice_analysis,
)
from averif.store.hashing import collect_input_files, simulation_hash
from averif.testing import SyntheticContext

_EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
_VACASK_BIN = resolve_vacask_binary()
_HAS_VACASK_CADNIP = (
    (Path(_VACASK_BIN).is_file() or shutil.which(_VACASK_BIN) is not None)
    and probe_vacask(_VACASK_BIN)[1]
)


# ---------------------------------------------------------------------------
# Unit tests (no vacask binary required)
# ---------------------------------------------------------------------------


def test_registry_resolves_vacask():
    assert "vacask" in available_simulators()
    sim = create_adapter("vacask")
    assert isinstance(sim, VacaskSimulator)
    assert sim.name == "vacask"


def test_translate_spice_analyses():
    assert translate_spice_analysis(".op\n") == ("op", ["analysis op1 op"])

    kind, lines = translate_spice_analysis(".dc Vin -0.5 0.5 10m\n")
    assert kind == "dc"
    assert lines == [
        'sweep dc_sweep instance="vin" parameter="dc" from=-0.5 to=0.5 step=0.01',
        "  analysis dc1 op",
    ]

    kind, lines = translate_spice_analysis(".ac dec 20 1 1G\n")
    assert kind == "ac"
    assert lines == ['analysis ac1 ac from=1 to=1000000000 mode="dec" points=20']

    kind, lines = translate_spice_analysis(".tran 1p 10n 0 50p\n")
    assert kind == "tran"
    assert lines == ["analysis tran1 tran step=1e-12 stop=1e-08 start=0 maxstep=5e-11"]

    kind, lines = translate_spice_analysis(".noise v(csa_out) Iqin dec 20 1k 10G\n")
    assert kind == "noise"
    assert lines == [
        'analysis noise1 noise out="csa_out" in="iqin" from=1000 to=10000000000 mode="dec" points=20'
    ]


def test_sanitize_spice_lifts_pwl_and_unbinds_swept_dc():
    tb = "\n".join(
        [
            "* testbench",
            "Vdd vdd 0 1.8",
            "Vip inp 0 'vcm+vos/2'",
            "Vin inn 0 'vcm-vos/2'",
            "Vstep in 0 pwl(0 'vcm-vstep/2' 10n 'vcm+vstep/2')",
            "Iqin pad 0 dc 0 ac 1 pwl(0 0 20n 0 21n 1u 22n 0)",
        ]
    )
    sanitized, lifted = _sanitize_spice_for_vacask(
        tb,
        swept_sources={"vip"},
        params={"vcm": 0.9, "vstep": 0.2, "vos": 0.0},
    )
    assert "Vip inp 0 0" in sanitized
    assert "Vin inn 0 'vcm-vos/2'" in sanitized
    assert "* lifted PWL source vstep to top.sim" in sanitized
    assert "* lifted PWL source iqin to top.sim" in sanitized
    assert "model _averif_pwl_vsrc vsource" in lifted
    assert "model _averif_pwl_isrc isource" in lifted
    assert any(
        line == 'vstep (in 0) _averif_pwl_vsrc type="pwl" wave=[0, 0.8, 1e-08, 1]'
        for line in lifted
    )
    assert any(
        line
        == 'iqin (pad 0) _averif_pwl_isrc dc=0 mag=1 type="pwl" wave=[0, 0, 2e-08, 0, 2.1e-08, 1e-06, 2.2e-08, 0]'
        for line in lifted
    )


def test_save_expr_handles_ac_vs_time_domain_and_currents():
    assert _save_expr("out", analysis_kind="tran", lowercase=True) == "v(out)"
    assert _save_expr("OUT", analysis_kind="ac", lowercase=True) == "dv(out)"
    assert _save_expr("OUT", analysis_kind="ac", lowercase=False) == "dv(OUT)"
    assert _save_expr("Vdd:p", analysis_kind="op", lowercase=True) == "i(vdd)"
    assert _save_expr("i(Vdd)", analysis_kind="ac", lowercase=True) == "di(vdd)"
    assert _save_expr("Vdd#branch", analysis_kind="op", lowercase=True) == "i(vdd)"
    assert _save_expr("vdd:flow(br)", analysis_kind="op", lowercase=True) == "i(vdd)"
    assert _save_expr("xota:n1", analysis_kind="tran", lowercase=True) == "v('xota:n1')"


def test_render_native_sim_and_mc_pinning(tmp_path: Path):
    dut = tmp_path / "dut.sim"
    dut.write_text("subckt rc (in out)\n  r1 (in out) resistor r=1k\nends\n", encoding="utf-8")
    tb = tmp_path / "tb_ac.sim"
    tb.write_text("v1 (in 0) vsource dc=0 mag=1\nx1 (in out) rc\n", encoding="utf-8")
    ana = tmp_path / "ac.sim"
    ana.write_text('analysis ac1 ac from=1 to=1e6 mode="dec" points=10\n', encoding="utf-8")
    corner = tmp_path / "tt.sim"
    corner.write_text('load "resistor.osdi"\n', encoding="utf-8")

    sim = VacaskSimulator(binary="vacask", options={"reltol": "1e-4"})
    req = SimRequest(
        netlist=dut,
        testbench=tb,
        analysis="ac",
        analysis_template=ana,
        corner="tt",
        corner_file=corner,
        params={"rval": 1000.0},
        save=("role:output",),
        resolved={"role:output": "out"},
        temperature=85.0,
        mc=3,
    )
    rendered = sim.render(req)
    assert rendered.filename == "top.sim"
    assert rendered.extra_files == {}
    assert f'include "{corner.resolve()}"' in rendered.text
    assert f'include "{dut.resolve()}"' in rendered.text
    assert "options temp=85 reltol=1e-4" in rendered.text
    assert "save dv(out)" in rendered.text
    assert "mc mc1 samples=1 seed=3 lh=0" in rendered.text
    assert "endmc" in rendered.text


def test_render_portable_cir_creates_auxiliary_circuit(tmp_path: Path):
    dut = tmp_path / "dut.cir"
    dut.write_text(".subckt rc in out\nR1 in out 1k\n.ends\n", encoding="utf-8")
    tb = tmp_path / "tb_op.cir"
    tb.write_text("V1 in 0 {vin}\nX1 in out rc\n", encoding="utf-8")
    ana = tmp_path / "op.cir"
    ana.write_text(".op\n", encoding="utf-8")

    sim = VacaskSimulator(binary="/nonexistent/vacask")
    req = SimRequest(
        netlist=dut,
        testbench=tb,
        analysis="dcop",
        analysis_template=ana,
        corner="tt",
        corner_file=None,
        params={"vin": 1.2},
        save=("role:output", "role:supply"),
        resolved={"role:output": "out", "role:supply": "V1:p"},
        temperature=27.0,
    )
    rendered = sim.render(req)
    assert "circuit.cir" in rendered.extra_files
    assert 'include "circuit.cir" lang=ngspice' in rendered.text
    assert "save v(out) i(v1)" in rendered.text
    assert "print hierarchy" in rendered.text
    cir = rendered.extra_files["circuit.cir"]
    assert ".param vin=1.2" in cir
    assert "V1 in 0 1.2" in cir


def test_render_rejects_spectre_scs_deck(tmp_path: Path):
    dut = tmp_path / "dut.cir"
    dut.write_text(".subckt d a\n.ends\n", encoding="utf-8")
    tb = tmp_path / "stb.scs"
    tb.write_text("// spectre\n", encoding="utf-8")

    sim = VacaskSimulator()
    req = SimRequest(
        netlist=dut,
        testbench=tb,
        analysis="stb",
        analysis_template=None,
        corner="tt",
        corner_file=None,
        params={},
        save=("loopGain",),
        resolved={"loopGain": "loopGain"},
    )
    with pytest.raises(RuntimeError, match="Spectre-native"):
        sim.render(req)


def test_parse_vacask_hierarchy_and_instances():
    hier = "\n".join(
        [
            "vdd (model=__vsource__, device=vsource)",
            "xota (model=ota_5t, device=__hierarchical__)",
            "xota:m1 (model=nch, device=sp_mos1)",
            "xota:xm2:m1 (model=sg13g2_lv_pmos_psp, device=psp103va)",
            "cload (model=__cap__, device=sp_capacitor)",
        ]
    )
    assert parse_vacask_hierarchy_mos(hier) == ["xota:m1", "xota:xm2:m1"]

    inst_log = "\n".join(
        [
            "Osdi device instance xota:m1 of model nch",
            "Output variables:",
            "  i_d = 1.98e-05",
            "  vds = 0.72",
            "  vdsat = 0.14",
            "  gm = 1.2e-04",
            "  vth = 0.45",
            "Osdi device instance xota:xm2:m1 of model sg13g2_lv_pmos_psp",
            "Output variables:",
            "  ids = -1.98e-05",
            "  vds = -0.65",
            "  vdsat = -0.18",
            "  gm = 1.1e-04",
            "  vth = -0.42",
        ]
    )
    op = parse_vacask_instances(inst_log)
    assert set(op.devices) == {"xota.m1", "xota.xm2"}
    assert op.devices["xota.m1"].id == pytest.approx(1.98e-5)
    assert op.devices["xota.m1"].vds_margin == pytest.approx(0.72 - 0.14)
    assert op.devices["xota.xm2"].device_type == "pmos"
    assert op.devices["xota.xm2"].vds_margin == pytest.approx(0.65 - 0.18)


def test_raw_reader_parses_vacask_whitespace_headers_and_swept_op(tmp_path: Path):
    raw_file = tmp_path / "dc1.raw"
    header = (
        "Title: dc_sweep\n"
        "Date: Fri Dec 25 2026\n"
        "Plotname: Operating Point\n"
        "Flags: real\n"
        "No. Variables: 2\n"
        "No. Points: 3\n"
        "Variables:\n"
        "  0  dc_sweep  voltage\n"
        "  1  out       voltage\n"
        "Binary:\n"
    ).encode("ascii")
    data = np.array([0.0, 1.8, 0.9, 0.9, 1.8, 0.0], dtype="<f8").tobytes()
    raw_file.write_bytes(header + data)

    parsed = read_raw(raw_file)
    assert np.allclose(parsed["x"], [0.0, 0.9, 1.8])
    assert np.allclose(parsed["signals"]["out"], [1.8, 0.9, 0.0])


def test_hashing_tracks_vacask_load_and_extra_files(tmp_path: Path):
    osdi = tmp_path / "foo.osdi"
    osdi.write_bytes(b"v1")
    deck = 'load "foo.osdi"\n'
    files = collect_input_files(deck, tmp_path, search_paths=[tmp_path])
    assert osdi.resolve() in files

    h1 = simulation_hash(
        simulator="vacask",
        simulator_version="0.4",
        version_tag="v1",
        deck_text=deck,
        input_hashes={str(osdi): "abc"},
        extra_files={"circuit.cir": "V1 a 0 1\n"},
    )
    h2 = simulation_hash(
        simulator="vacask",
        simulator_version="0.4",
        version_tag="v1",
        deck_text=deck,
        input_hashes={str(osdi): "abc"},
        extra_files={"circuit.cir": "V1 a 0 2\n"},
    )
    assert h1 != h2


def test_config_and_planner_route_sim_testbench_to_vacask(tmp_path: Path):
    (tmp_path / "dut").mkdir()
    (tmp_path / "tb").mkdir()
    (tmp_path / "analyses").mkdir()
    (tmp_path / "models").mkdir()
    (tmp_path / "dut" / "dut.sim").write_text("subckt d (a)\nends\n", encoding="utf-8")
    (tmp_path / "tb" / "stb.sim").write_text("v1 (a 0) vsource dc=0\n", encoding="utf-8")
    (tmp_path / "analyses" / "stb.sim").write_text(
        'analysis stb1 acstb from=1 to=1e6 mode="dec" points=5\n', encoding="utf-8"
    )
    (tmp_path / "models" / "tt.sim").write_text("// tt\n", encoding="utf-8")
    (tmp_path / "spec.py").write_text(
        "from averif import Spec, gt, lib\n"
        "spec = Spec('demo')\n"
        "spec.check(id='PM', text='Phase margin', measure=lib.phase_margin, args={'probe': 'loopGain'}, limit=gt('45 deg'))\n",
        encoding="utf-8",
    )
    (tmp_path / "project.toml").write_text(
        "[project]\nname = 'demo'\n\n"
        "[simulator]\ndefault = 'ngspice'\n\n"
        "[simulator.vacask]\nnum_threads = 2\nblas_threads = 1\n\n"
        "[corners.vacask.files]\ntt = 'models/tt.sim'\n",
        encoding="utf-8",
    )
    (tmp_path / "design.toml").write_text(
        "name = 'demo'\nnetlist = 'dut/dut.sim'\n\n"
        "[testbenches]\nstb = 'tb/stb.sim'\n\n"
        "[analyses]\nstb = 'stb'\n",
        encoding="utf-8",
    )
    project = load_project_config(tmp_path)
    design = load_design(tmp_path)
    assert project.vacask_num_threads == 2
    assert project.vacask_blas_threads == 1
    assert project.corner_file("tt", "vacask") == (tmp_path / "models" / "tt.sim").resolve()
    assert route_simulator(project, design, "stb") == "vacask"

    plan_res = averif.plan(root=tmp_path, corner="tt")
    assert plan_res.simulator_for("PM") == "vacask"
    assert plan_res.traces["PM"][0][1].sims[0].routed_simulator == "vacask"


def test_doctor_vacask_check_states(tmp_path: Path):
    ok_checks = collect_checks(
        which=lambda name: f"/usr/bin/{name}",
        environ={},
        cwd=tmp_path,
        probe_ngspice=lambda _b: (47, True),
        probe_vacask=lambda _b: ("This is vacask 0.4.", True),
    )
    by_name = {c.name: c for c in ok_checks}
    assert by_name["vacask"].status == "OK"
    assert "CADNIP: yes" in by_name["vacask"].detail

    no_cadnip = collect_checks(
        which=lambda name: f"/usr/bin/{name}",
        environ={},
        cwd=tmp_path,
        probe_ngspice=lambda _b: (47, True),
        probe_vacask=lambda _b: ("This is vacask 0.3.", False),
    )
    by_name_nc = {c.name: c for c in no_cadnip}
    assert by_name_nc["vacask"].status == "WARN"
    assert "CADNIP: no" in by_name_nc["vacask"].detail


def test_doctor_vacask_only_warns_missing_ngspice_and_exits_zero(tmp_path: Path):
    checks = collect_checks(
        which=lambda name: "/usr/bin/vacask" if name == "vacask" else None,
        environ={},
        cwd=tmp_path,
        probe_vacask=lambda _b: ("This is vacask 0.4.", False),
    )
    by_name = {c.name: c for c in checks}
    assert by_name["ngspice"].status == "WARN"
    assert by_name["vacask"].status == "WARN"
    assert doctor_exit(checks) == 0


# ---------------------------------------------------------------------------
# Live tests (require vacask 0.4 binary; run via `nox -s vacask`)
# ---------------------------------------------------------------------------


@pytest.mark.vacask
def test_live_native_sim_rc_ac_and_tran(tmp_path: Path):
    dut = tmp_path / "dut.sim"
    dut.write_text(
        'load "resistor.osdi"\n'
        'load "capacitor.osdi"\n'
        "model rmod resistor\n"
        "model cmod capacitor\n"
        "subckt rc (in out)\n"
        "  r1 (in out) rmod r=1k\n"
        "  c1 (out 0) cmod c=1u\n"
        "ends\n",
        encoding="utf-8",
    )
    tb = tmp_path / "tb.sim"
    tb.write_text(
        "model vsrc vsource\n"
        'v1 (in 0) vsrc dc=0 mag=1 type="pwl" wave=[0, 0, 1u, 1, 10m, 1]\n'
        "x1 (in out) rc\n",
        encoding="utf-8",
    )
    ac_ana = tmp_path / "ac.sim"
    ac_ana.write_text('analysis ac1 ac from=1 to=1e5 mode="dec" points=20\n', encoding="utf-8")
    tran_ana = tmp_path / "tran.sim"
    tran_ana.write_text("analysis tran1 tran step=50u stop=5m\n", encoding="utf-8")

    sim = VacaskSimulator()

    ac_req = SimRequest(
        netlist=dut,
        testbench=tb,
        analysis="ac",
        analysis_template=ac_ana,
        corner="tt",
        corner_file=None,
        params={},
        save=("out",),
        resolved={"out": "out"},
    )
    ac_dir = tmp_path / "run_ac"
    ac_res = sim.run(sim.render(ac_req), ac_dir)
    assert ac_res["ok"], ac_res["log"]
    ac_waves = sim.dataset(ac_res["raw_dir"], ("out",), {"out": "out"})
    w = ac_waves["out"]
    # f_c = 1 / (2 * pi * 1k * 1u) ~= 159.15 Hz -> |H(fc)| ~= -3.01 dB
    fc = 1.0 / (2.0 * math.pi * 1e3 * 1e-6)
    mag_db_fc = float(np.interp(fc, w.x, 20.0 * np.log10(np.abs(w.y))))
    assert mag_db_fc == pytest.approx(-3.01, abs=0.25)

    tran_req = SimRequest(
        netlist=dut,
        testbench=tb,
        analysis="tran",
        analysis_template=tran_ana,
        corner="tt",
        corner_file=None,
        params={},
        save=("out",),
        resolved={"out": "out"},
    )
    tran_dir = tmp_path / "run_tran"
    tran_res = sim.run(sim.render(tran_req), tran_dir)
    assert tran_res["ok"], tran_res["log"]
    tran_waves = sim.dataset(tran_res["raw_dir"], ("out",), {"out": "out"})
    wt = tran_waves["out"]
    # After 5 tau (5 ms), step response approaches 1 - e^-5 ~= 0.9933
    assert float(wt.y[-1]) == pytest.approx(1.0 - math.exp(-5.0), abs=0.02)


@pytest.mark.vacask
def test_live_native_sim_acstb_phase_margin(tmp_path: Path):
    """Native VACASK `acstb` analysis exposes `loopGain` compatible with `lib.phase_margin`."""
    dut = tmp_path / "dut.sim"
    dut.write_text(
        'load "resistor.osdi"\n'
        'load "capacitor.osdi"\n'
        "model rmod resistor\n"
        "model cmod capacitor\n"
        "model gm1 vccs\n"
        "subckt opamp (inp inn out)\n"
        "  g1 (n1 0 inp inn) gm1 gain=1m\n"
        "  r1 (n1 0) rmod r=100k\n"
        "  c1 (n1 0) cmod c=10p\n"
        "  g2 (out 0 n1 0) gm1 gain=1m\n"
        "  r2 (out 0) rmod r=10k\n"
        "  c2 (out 0) cmod c=1p\n"
        "ends\n",
        encoding="utf-8",
    )
    tb = tmp_path / "tb_stb.sim"
    tb.write_text(
        "model vsrc vsource\n"
        "vcm (inp 0) vsrc dc=0\n"
        "x1 (inp inn out) opamp\n"
        "vprobe (out inn) vsrc dc=0\n",
        encoding="utf-8",
    )
    ana = tmp_path / "stb.sim"
    ana.write_text(
        'analysis stb1 acstb probe="vprobe" from=1 to=1e9 mode="dec" points=20\n',
        encoding="utf-8",
    )

    sim = VacaskSimulator()
    req = SimRequest(
        netlist=dut,
        testbench=tb,
        analysis="stb",
        analysis_template=ana,
        corner="tt",
        corner_file=None,
        params={},
        save=("loopGain",),
        resolved={"loopGain": "loopGain"},
    )
    res = sim.run(sim.render(req), tmp_path / "run_stb")
    assert res["ok"], res["log"]
    waves = sim.dataset(res["raw_dir"], ("loopGain",), {"loopGain": "loopGain"})
    lg = waves["loopGain"]
    assert lg.phase_deg is not None
    # Two-pole loop (100 dB DC gain, p1 ~= 159 kHz, p2 ~= 15.9 MHz) has well-defined positive PM.
    dc_db = 20.0 * math.log10(float(abs(lg.y[0])))
    assert dc_db > 40.0
    pm = lib.phase_margin(SyntheticContext(waves={"loopGain": lg}), "loopGain")
    assert 0.0 < pm < 95.0


@pytest.mark.vacask
@pytest.mark.skipif(
    not _HAS_VACASK_CADNIP,
    reason="requires VACASK built with CADNIP_PARSERS=ON for portable .cir decks",
)
def test_live_ota_full_flow_oppoint_mc_and_ngspice_correlation(tmp_path: Path):
    """Run ota_full_flow on VACASK: verify OP oppoints, MC seeds, and correlation with ngspice."""
    proj = tmp_path / "ota_full_flow"
    shutil.copytree(
        _EXAMPLES / "ota_full_flow",
        proj,
        ignore=shutil.ignore_patterns("store", "reports", "__pycache__", "*.pyc"),
    )

    res_vac = averif.run("ota_5t", root=proj, profile="smoke", corner="tt", simulator="vacask")
    assert res_vac.exit_code == 0
    vac_checks = {c["id"]: c for c in res_vac.scorecard["checks"]}
    assert vac_checks["P1"]["status"] == "PASS"
    assert vac_checks["OP1"]["status"] == "PASS"
    assert vac_checks["G1"]["status"] == "PASS"

    # Verify oppoint devices are extracted cleanly.
    sim_op = averif.simulate("dcop", root=proj, design="ota_5t", simulator="vacask", corner="tt")
    assert sim_op.oppoint is not None
    assert len(sim_op.oppoint.devices) >= 6

    # Verify MC sample pinning produces distinct reproducible trials.
    mc1a = averif.simulate(
        "dcop", root=proj, design="ota_5t", simulator="vacask", corner="mc", mc=1, save=["role:output"]
    )
    mc1b = averif.simulate(
        "dcop", root=proj, design="ota_5t", simulator="vacask", corner="mc", mc=1, save=["role:output"]
    )
    mc2 = averif.simulate(
        "dcop", root=proj, design="ota_5t", simulator="vacask", corner="mc", mc=2, save=["role:output"]
    )
    v1a = float(mc1a.waves["role:output"].y[0])
    v1b = float(mc1b.waves["role:output"].y[0])
    v2 = float(mc2.waves["role:output"].y[0])
    assert v1a == pytest.approx(v1b, rel=1e-9)
    assert v1a != pytest.approx(v2, abs=1e-6)

    # Cross-check against ngspice when available.
    if shutil.which("ngspice") is not None:
        res_ng = averif.run("ota_5t", root=proj, profile="smoke", corner="tt", simulator="ngspice")
        ng_checks = {c["id"]: c for c in res_ng.scorecard["checks"]}
        assert vac_checks["P1"]["value"] == pytest.approx(ng_checks["P1"]["value"], rel=0.05)
        assert vac_checks["G1"]["value"] == pytest.approx(ng_checks["G1"]["value"], abs=1.5)
