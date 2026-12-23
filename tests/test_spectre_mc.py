"""Spectre Monte Carlo wrapping and PSF discovery under mcAverif raw/."""

from __future__ import annotations

from pathlib import Path

from averif.sim.base import SimRequest
from averif.sim.psf import find_analysis_files
from averif.sim.spectre import SpectreSimulator, _maybe_wrap_montecarlo


def test_montecarlo_wrap_pins_firstrun_without_seed_by_default():
    lines = _maybe_wrap_montecarlo(["tran_strobe tran stop=1.2n"], 3)
    assert lines[0].startswith("mcAverif montecarlo")
    assert "firstrun=3" in lines[0]
    assert "seed=" not in lines[0]
    assert "variations=mismatch" in lines[0]
    assert lines[1].strip().startswith("tran_strobe")
    assert lines[-1] == "}"


def test_montecarlo_wrap_emits_user_seed():
    lines = _maybe_wrap_montecarlo(["tran_strobe tran stop=1.2n"], 3, seed=7)
    assert "seed=7" in lines[0]


def test_montecarlo_wrap_honors_variations_process():
    lines = _maybe_wrap_montecarlo(["dcOp dc"], 1, variations="process")
    assert "variations=process" in lines[0]


def test_montecarlo_wrap_skipped_without_mc():
    assert _maybe_wrap_montecarlo(["dcOp dc"], None) == ["dcOp dc"]


def _spectre_request(tmp_path: Path, **overrides: object) -> SimRequest:
    tb = tmp_path / "tb.scs"
    tb.write_text("Vdd vdd 0 dc 1.2\n", encoding="utf-8")
    dut = tmp_path / "dut.scs"
    dut.write_text("subckt x a\nends x\n", encoding="utf-8")
    fields: dict[str, object] = {
        "analysis": "dcop",
        "testbench": tb,
        "netlist": dut,
        "corner_file": None,
        "params": {"vdd": 1.2},
        "save": ("role:output",),
        "resolved": {"role:output": "out"},
        "corner": "tt",
    }
    fields.update(overrides)
    return SimRequest(**fields)  # type: ignore[arg-type]


def test_render_uses_simulator_defaults_when_nothing_supplied(tmp_path: Path):
    # No user options and no temperature -> simulatorOptions carries only the
    # rawfmt output plumbing; every simulation parameter is Spectre's default.
    rendered = SpectreSimulator().render(_spectre_request(tmp_path))
    assert "simulatorOptions options rawfmt=psfbin" in rendered.text
    assert "reltol" not in rendered.text
    assert "temp=" not in rendered.text
    assert "homotopy" not in rendered.text


def test_render_emits_only_user_options_and_temperature(tmp_path: Path):
    sim = SpectreSimulator(options={"reltol": "1e-5"})
    request = _spectre_request(tmp_path, params={"temperature": 125.0})
    rendered = sim.render(request)
    assert "simulatorOptions options temp=125 reltol=1e-5" in rendered.text
    assert "vabstol" not in rendered.text


def test_find_analysis_prefers_iteration_dc_over_montecarlo_sidecar(tmp_path: Path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "mcAverif_dcOp.montecarlo").write_bytes(b"not-a-wave")
    wave = raw / "mcAverif-001_dcOp.dc"
    wave.write_bytes(b"psf")
    found = find_analysis_files(raw)
    assert found["dc"] == wave


def test_trace_run_accepts_any_wave_when_save_all_or_allpub():
    import pytest
    from averif.measure import TraceRun

    for token in ("*", "all", "allpub"):
        tr = TraceRun((token,))
        assert tr.wave("v50_est") is not None
        assert tr.wave("pixel.trimbit<0>") is not None

    sel = TraceRun(("out",))
    assert sel.wave("out") is not None
    with pytest.raises(KeyError, match="was not saved"):
        sel.wave("v50_est")


def test_spectre_render_save_allpub_and_all(tmp_path: Path):
    sim = SpectreSimulator()
    r_pub = sim.render(_spectre_request(tmp_path, save=("allpub",), resolved={"allpub": "allpub"}))
    assert "saveOptions options save=allpub" in r_pub.text
    assert "\nsave " not in r_pub.text

    r_all = sim.render(_spectre_request(tmp_path, save=("all",), resolved={"all": "all"}))
    assert "saveOptions options save=all" in r_all.text
    assert "\nsave " not in r_all.text

    r_both = sim.render(
        _spectre_request(tmp_path, save=("all", "allpub"), resolved={"all": "all", "allpub": "allpub"})
    )
    assert "saveOptions options save=all" in r_both.text


def test_spectre_render_escapes_angle_bracket_bus_nets_and_aliases_unescape(tmp_path: Path):
    from averif.sim.spectre import _aliases, _escape_spectre_net

    sim = SpectreSimulator()
    nets = ("v50_est", "pixel.trimbit<0>", "pixel.I31.I8<1>.net4")
    rendered = sim.render(_spectre_request(tmp_path, save=nets, resolved={n: n for n in nets}))
    assert r"save v50_est pixel.trimbit\<0\> pixel.I31.I8\<1\>.net4" in rendered.text
    # Already escaped names must not be double-escaped.
    assert _escape_spectre_net(r"pixel.trimbit\<0\>") == r"pixel.trimbit\<0\>"
    assert "pixel.trimbit<0>" in _aliases(r"pixel.trimbit\<0\>")


def test_montecarlo_chunked_wrap_and_psf_lookup(tmp_path: Path):
    lines = _maybe_wrap_montecarlo(["tran_t tran stop=5u"], 26, numruns=25, seed=42)
    assert lines[0].startswith("mcAverif montecarlo numruns=25 firstrun=26 seed=42 ")

    sim = SpectreSimulator()
    rendered = sim.render(
        _spectre_request(
            tmp_path,
            mc=28,
            mc_seed=42,
            mc_variations="mismatch",
            mc_chunk_start=26,
            mc_chunk_count=25,
        )
    )
    assert "mcAverif montecarlo numruns=25 firstrun=26 seed=42 variations=mismatch" in rendered.text

    raw = tmp_path / "raw_chunk"
    raw.mkdir()
    (raw / "mcAverif_tran.montecarlo").write_bytes(b"meta")
    f1 = raw / "mcAverif-001_tran.tran.tran"
    f2 = raw / "mcAverif-002_tran.tran.tran"
    f1.write_bytes(b"psf1")
    f2.write_bytes(b"psf2")
    assert find_analysis_files(raw, mc_index=1)["tran"] == f1
    assert find_analysis_files(raw, mc_index=2)["tran"] == f2
    assert find_analysis_files(raw, mc_index=3) == {}


def test_scheduler_sorts_chunk_leaders_first():
    from averif.executor.scheduler import _cond_sort_key
    from averif.planner import Condition

    conds = [
        Condition("mc", mc, {}, {}, {"mc": mc}, "mismatch", 42, ((mc - 1) // 25) * 25 + 1, 25)
        for mc in range(1, 51)
    ]
    ordered = [c.mc for c in sorted(conds, key=_cond_sort_key)]
    assert ordered[:2] == [1, 26]
    assert ordered[2:4] == [2, 27]
