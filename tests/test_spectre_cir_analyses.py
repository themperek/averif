"""Portable SPICE analysis templates translated for Spectre."""

from __future__ import annotations

from pathlib import Path

import pytest

from averif.sim.spectre import _DC_OP, _DC_OP_INFO, _cir_analysis_to_spectre, _maybe_wrap_montecarlo


def _translate(tmp_path: Path, text: str, analysis: str, **values: str) -> list[str]:
    template = tmp_path / f"{analysis}.cir"
    template.write_text(text, encoding="utf-8")
    return _cir_analysis_to_spectre(template, values, analysis)


def test_tran_with_options_and_maxstep(tmp_path: Path):
    lines = _translate(tmp_path, "* hit\n.option reltol=1e-4\n.tran 0.2n {tstop} 0 1n\n", "tran_hit", tstop="300n")
    assert lines == ["tran_hitOptions options reltol=1e-4", "tran_hit tran stop=300n maxstep=1n"]


def test_dc_sweep_of_a_source(tmp_path: Path):
    lines = _translate(tmp_path, ".dc Vthr {lo} {hi} 0.1m\n", "dc_thr", lo="0.3", hi="0.5")
    assert lines == ["dc_thr dc dev=Vthr param=dc start=0.3 stop=0.5 step=0.1m"]


def test_noise_referred_to_a_source(tmp_path: Path):
    assert _translate(tmp_path, ".noise v(csa_out) Iqin dec 20 1k 10G\n", "noise") == [
        "noise (csa_out 0) noise start=1k stop=10G dec=20 iprobe=Iqin"
    ]
    assert _translate(tmp_path, ".noise v(outp, outn) Vin dec 10 1 1G\n", "noise") == [
        "noise (outp outn) noise start=1 stop=1G dec=10 iprobe=Vin"
    ]


def test_op_and_ac(tmp_path: Path):
    assert _translate(tmp_path, ".op\n", "dcop") == [_DC_OP, _DC_OP_INFO]
    assert _translate(tmp_path, ".ac dec 10 1 1G\n", "ac") == [_DC_OP, "ac ac start=1 stop=1G dec=10"]
    assert "homotopy" not in _DC_OP
    assert "maxiters" not in _DC_OP


def test_malformed_ac_raises_instead_of_inventing_a_sweep(tmp_path: Path):
    with pytest.raises(RuntimeError, match="unsupported .ac"):
        _translate(tmp_path, ".ac lin 5 1 10\n", "ac")


def test_tran_without_stop_or_tstop_raises(tmp_path: Path):
    with pytest.raises(RuntimeError, match="stop"):
        _translate(tmp_path, ".tran 1p\n", "tran_hit")


def test_malformed_noise_raises(tmp_path: Path):
    with pytest.raises(RuntimeError, match="unsupported .noise"):
        _translate(tmp_path, ".noise v(out)\n", "noise")


def test_montecarlo_keeps_options_outside_the_block():
    wrapped = _maybe_wrap_montecarlo(["tran_hitOptions options reltol=1e-4", "tran_hit tran stop=300n"], 3)
    assert wrapped[0] == "tran_hitOptions options reltol=1e-4"
    assert wrapped[1].startswith("mcAverif montecarlo numruns=1 firstrun=3 ")
    assert wrapped[2:] == ["    tran_hit tran stop=300n", "}"]


def test_spectre_verilog_a_emits_ahdl_include_and_hashes(tmp_path: Path):
    from averif.config import load_project_config
    from averif.errors import PlanError
    from averif.sim import create_adapter
    from averif.sim.base import SimRequest
    from averif.sim.spectre import SpectreSimulator
    from averif.store.hashing import HashCache, collect_input_files, simulation_hash

    va_dir = tmp_path / "va"
    va_dir.mkdir()
    va_file = va_dir / "helper.va"
    va_file.write_text('`include "disciplines.vams"\nmodule helper(a); inout a; electrical a; endmodule\n', encoding="utf-8")
    dut = tmp_path / "dut.scs"
    dut.write_text("simulator lang=spectre\n", encoding="utf-8")
    tb = tmp_path / "tb.scs"
    tb.write_text("simulator lang=spectre\nV1 (a 0) vsource dc=1\n", encoding="utf-8")
    (tmp_path / "project.toml").write_text(
        '[project]\nname = "va_demo"\n[simulator]\ndefault = "spectre"\n'
        '[simulator.spectre]\nverilog_a = ["va/helper.va"]\n',
        encoding="utf-8",
    )

    cfg = load_project_config(tmp_path)
    adapter = create_adapter("spectre", cfg)
    assert isinstance(adapter, SpectreSimulator)
    assert adapter.verilog_a == [va_file.resolve()]

    req = SimRequest(
        analysis="dcop",
        testbench=tb,
        netlist=dut,
        corner_file=None,
        params={},
        save=("a",),
        resolved={"a": "a"},
        corner="nominal",
    )
    rendered = adapter.render(req)
    assert f'ahdl_include "{va_file.resolve()}"' in rendered.text
    assert va_file.resolve() in rendered.seed_files

    hcache = HashCache(tmp_path / "hashes.json")

    def _digest() -> str:
        files = collect_input_files(
            rendered.text,
            tmp_path,
            seed_files=rendered.seed_files,
            search_paths=rendered.search_paths,
        )
        return simulation_hash(
            deck_text=rendered.text,
            input_hashes={str(p): hcache.file_sha256(p) for p in files},
            simulator="spectre",
            simulator_version="23.1",
            version_tag=adapter.version_tag,
        )

    h1 = _digest()
    va_file.write_text(va_file.read_text(encoding="utf-8") + "// change\n", encoding="utf-8")
    h2 = _digest()
    assert h1 != h2

    missing = SpectreSimulator(verilog_a=[tmp_path / "missing.va"])
    with pytest.raises(PlanError, match="Verilog-A file not found"):
        missing.render(req)


def test_spectre_missing_signal_hints():
    from averif.sim.spectre import _missing_signal_message

    branch = _missing_signal_message("Vsupply:p", "Vsupply:p", Path("/tmp/raw"), "dc")
    assert "branch current probe" in branch and "case-sensitive" in branch
    noise = _missing_signal_message("vout", "vout", Path("/tmp/raw"), "noise")
    assert "onoise_spectrum" in noise
    node = _missing_signal_message("Vout", "Vout", Path("/tmp/raw"), "tran")
    assert "node names are case-sensitive" in node
