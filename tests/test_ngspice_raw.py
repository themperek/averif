"""Unit tests for ngspice .raw parsing and adapter rendering (no ngspice required)."""

from __future__ import annotations

import stat
import sys
from pathlib import Path

import numpy as np
import pytest

from averif.sim.base import Rendered, SimRequest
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
    ac = tmp_path / "ac.cir"
    ac.write_text(".ac dec 10 1 1G\n", encoding="utf-8")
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
        analysis_template=ac,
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
    ac = tmp_path / "ac.cir"
    ac.write_text(".ac dec 10 1 1G\n", encoding="utf-8")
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
        analysis_template=ac,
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

    sim = NgspiceSimulator(num_threads=1)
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


def _minimal_request(tmp_path: Path, *, template: Path | None, **overrides: object) -> SimRequest:
    tb = tmp_path / "tb.cir"
    tb.write_text("* tb\n", encoding="utf-8")
    dut = tmp_path / "dut.cir"
    dut.write_text(".subckt x a\n.ends\n", encoding="utf-8")
    corner = tmp_path / "models.cir"
    corner.write_text("* corner\n", encoding="utf-8")
    fields: dict[str, object] = {
        "analysis": "ac",
        "testbench": tb,
        "netlist": dut,
        "corner_file": corner,
        "params": {"vdd": 1.2},
        "save": ("role:output",),
        "resolved": {"role:output": "out"},
        "corner": "tt",
        "analysis_template": template,
    }
    fields.update(overrides)
    return SimRequest(**fields)  # type: ignore[arg-type]


def test_render_omits_temp_threads_seed_when_unsupplied(tmp_path: Path):
    # Nothing supplied by the user -> no TEMP, no thread pin, no seed line;
    # ngspice defaults apply.
    ac = tmp_path / "ac.cir"
    ac.write_text(".ac dec 10 1 1G\n", encoding="utf-8")
    request = _minimal_request(tmp_path, template=ac, mc=3)
    rendered = NgspiceSimulator().render(request)
    assert ".option TEMP" not in rendered.text
    assert "num_threads" not in rendered.text
    assert ".option seed" not in rendered.text


def test_render_emits_explicit_temp_threads_and_seed(tmp_path: Path):
    ac = tmp_path / "ac.cir"
    ac.write_text(".ac dec 10 1 1G\n", encoding="utf-8")
    request = _minimal_request(
        tmp_path, template=ac, params={"temperature": 125.0}, mc=3, mc_seed=42
    )
    rendered = NgspiceSimulator(num_threads=2).render(request)
    assert ".option TEMP=125" in rendered.text
    assert "set num_threads=2" in rendered.text
    assert ".option seed=45" in rendered.text


def test_render_missing_analysis_template_raises(tmp_path: Path):
    request = _minimal_request(tmp_path, template=None, analysis="tran_hit")
    with pytest.raises(RuntimeError, match="no analysis template"):
        NgspiceSimulator().render(request)


def test_config_num_threads_unset_is_none(tmp_path: Path):
    from averif.config import load_project_config

    (tmp_path / "project.toml").write_text(
        '[project]\nname = "x"\n[simulator.ngspice]\n', encoding="utf-8"
    )
    assert load_project_config(tmp_path).ngspice_num_threads is None
    (tmp_path / "project.toml").write_text(
        '[project]\nname = "x"\n[simulator.ngspice]\nnum_threads = 4\n', encoding="utf-8"
    )
    assert load_project_config(tmp_path).ngspice_num_threads == 4


def _fake_ngspice(tmp_path: Path, log_text: str) -> Path:
    """Executable stand-in for ngspice: writes `log_text` and a stub raw file, exits 0."""
    script = tmp_path / "fake_ngspice.py"
    script.write_text(
        "\n".join(
            [
                f"#!{sys.executable}",
                "import sys",
                "from pathlib import Path",
                "",
                "args = sys.argv[1:]",
                "log_path = Path(args[args.index('-o') + 1])",
                f"log_path.write_text({log_text!r}, encoding='utf-8')",
                "(Path.cwd() / 'raw' / 'tran_hit.raw').write_bytes(b'stub')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


@pytest.mark.parametrize(
    "log_text",
    [
        # ngspice exits 0 and still writes a (truncated) .raw when a transient
        # aborts; the run must fail instead of looking like a completed sim.
        "doAnalyses: TRAN:  Timestep too small; time = 5.4736e-08, timestep = 1.25e-21\n"
        "run simulation(s) aborted\n",
        "run simulation(s) aborted\n",
        "Timestep too small; time = 3.0736e-08\n",
    ],
)
def test_run_fails_when_ngspice_aborts_mid_analysis(tmp_path: Path, log_text: str):
    sim = NgspiceSimulator(binary=str(_fake_ngspice(tmp_path, log_text)))
    rendered = Rendered(text="* deck\n.end\n", filename="top.cir")
    result = sim.run(rendered, tmp_path / "work")
    assert result["returncode"] == 0
    assert result["ok"] is False


def test_run_ok_when_ngspice_completes(tmp_path: Path):
    sim = NgspiceSimulator(binary=str(_fake_ngspice(tmp_path, "simulation completed\n")))
    rendered = Rendered(text="* deck\n.end\n", filename="top.cir")
    result = sim.run(rendered, tmp_path / "work")
    assert result["returncode"] == 0
    assert result["ok"] is True


def _fake_ngspice_counting(tmp_path: Path, *, abort_first: int) -> Path:
    """Fake ngspice aborting the first `abort_first` invocations, then clean.

    Invocation count lands in `tmp_path / "invocations.txt"`; every run
    writes the stub raw the adapter expects.
    """
    counter = tmp_path / "invocations.txt"
    abort_log = "doAnalyses: TRAN:  Timestep too small; time = 5e-08\nrun simulation(s) aborted\n"
    script = tmp_path / "fake_ngspice_counting.py"
    script.write_text(
        "\n".join(
            [
                f"#!{sys.executable}",
                "import sys",
                "from pathlib import Path",
                "",
                f"counter = Path({str(counter)!r})",
                "n = int(counter.read_text()) + 1 if counter.is_file() else 1",
                "counter.write_text(str(n))",
                "args = sys.argv[1:]",
                "log_path = Path(args[args.index('-o') + 1])",
                f"clean = n > {abort_first}",
                f"log_path.write_text('simulation completed\\n' if clean else {abort_log!r}, encoding='utf-8')",
                "(Path.cwd() / 'raw' / 'tran_hit.raw').write_bytes(b'stub')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def test_run_does_not_retry_after_abort(tmp_path: Path):
    # averif never rewrites simulation parameters: an aborted run fails in
    # one attempt with the deck exactly as rendered (no method flip, no gmin).
    sim = NgspiceSimulator(binary=str(_fake_ngspice_counting(tmp_path, abort_first=99)))
    deck = "* deck\n.control\nrun\n.endc\n.end\n"
    rendered = Rendered(text=deck, filename="top.cir")
    result = sim.run(rendered, tmp_path / "work")
    assert result["ok"] is False
    assert (tmp_path / "invocations.txt").read_text() == "1"
    assert "retrying" not in result["log"]
    assert (tmp_path / "work" / "top.cir").read_text() == deck


def test_run_no_retry_when_clean(tmp_path: Path):
    sim = NgspiceSimulator(binary=str(_fake_ngspice_counting(tmp_path, abort_first=0)))
    rendered = Rendered(text="* deck\n.control\nrun\n.endc\n.end\n", filename="top.cir")
    result = sim.run(rendered, tmp_path / "work")
    assert result["ok"] is True
    assert (tmp_path / "invocations.txt").read_text() == "1"
    assert "retrying" not in result["log"]
