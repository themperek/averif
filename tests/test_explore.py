"""Ad-hoc `averif sim`: one rendered analysis, waves or an operating point."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from averif.cli import main
from averif.errors import AverifError, PlanError
from averif.explore import format_report, simulate
from averif.sim.ngspice import NgspiceSimulator

_PROJECT = """\
[project]
name = "demo"

[simulator]
default = "ngspice"
max_jobs = 1
slots_dir = "slots"

[simulator.fake]
model = "ota"

[corners]
default = ["tt"]
files = { tt = "corners/tt.cir", ss = "corners/ss.cir" }

[corners.ngspice]
files = { tt = "corners/tt.cir", ss = "corners/ss.cir" }

[store]
path = "store"
"""

_DESIGN = """\
name = "demo"
netlist = "dut/dut.cir"

[testbenches]
tb = "tb/tb.cir"

[analyses]
dcop = "tb"
ac = "tb"

[roles]
output = "out"
cload = "cload_net"

[parameters]
temperature = "27"
cload = "1p"
ibias = "20u"
"""


def _project(tmp_path: Path, *, spectre_bench: bool = False) -> Path:
    root = tmp_path / "proj"
    (root / "dut").mkdir(parents=True)
    (root / "tb").mkdir()
    (root / "corners").mkdir()
    (root / "dut" / "dut.cir").write_text("* dut\nRdu n1 0 1k\n", encoding="utf-8")
    (root / "tb" / "tb.cir").write_text("* tb\nR1 out 0 {cload}\n", encoding="utf-8")
    (root / "corners" / "tt.cir").write_text("* tt\n", encoding="utf-8")
    (root / "corners" / "ss.cir").write_text("* ss\n", encoding="utf-8")
    design = _DESIGN
    if spectre_bench:
        (root / "tb" / "tb.scs").write_text("// spectre bench\n", encoding="utf-8")
        design = design.replace('tb = "tb/tb.cir"', 'tb = "tb/tb.scs"')
    (root / "project.toml").write_text(_PROJECT, encoding="utf-8")
    (root / "design.toml").write_text(design, encoding="utf-8")
    return root


def _write_op_raw(path: Path) -> None:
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


def _ok_run(runs: dict[str, int]):
    def _run(self, rendered, work_dir):
        del self, rendered
        runs["n"] += 1
        raw = Path(work_dir) / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        _write_op_raw(raw / "dcop.raw")
        return {"ok": True, "returncode": 0, "log": "ok\n", "raw_dir": raw}

    return _run


def test_fake_cli_prints_operating_point_and_wave_summary(tmp_path: Path, monkeypatch, capsys):
    root = _project(tmp_path)
    monkeypatch.chdir(root)
    assert main(["sim", "--analysis", "dcop", "--sim", "fake", "--set", "cload=2p"]) == 0
    out = capsys.readouterr().out
    assert "fake engine, synthetic data: not a circuit result" in out
    assert "demo  dcop  corner=tt  fake  ran" in out
    assert "set   cload=2p" in out
    assert "role:output" in out

    assert main(["sim", "--analysis", "ac", "--sim", "fake", "--save", "role:output"]) == 0
    out = capsys.readouterr().out
    assert "ymin" in out
    assert "role:output" in out

    assert main(["sim", "--analysis", "nope", "--sim", "fake"]) == 3
    err = capsys.readouterr().err
    assert "unknown analysis" in err


def test_ngspice_reuses_rendering_cache_and_prints_op(tmp_path: Path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.chdir(root)
    runs = {"n": 0}
    monkeypatch.setattr(NgspiceSimulator, "run", _ok_run(runs))

    first = simulate("dcop", params={"cload": "2p"}, simulator="ngspice")
    assert first.cached is False
    assert runs["n"] == 1
    deck = first.deck.read_text(encoding="utf-8")
    assert "cload=2p" in deck
    assert ".save all" in deck
    assert "tt.cir" in deck
    assert "R1 out 0 2p" in deck
    assert first.op is not None
    assert first.op["v(out)"] == pytest.approx(0.6)
    assert first.op["i(vdd)"] == pytest.approx(-4.0e-5)
    report = format_report(first, root=root)
    assert "ran" in report
    assert "600.00 mV" in report
    assert "-40.00 uA" in report

    second = simulate("dcop", params={"cload": "2p"}, simulator="ngspice")
    assert second.cached is True
    assert second.work_dir == first.work_dir
    assert runs["n"] == 1
    assert "cached" in format_report(second, root=root)

    slow = simulate("dcop", corner="ss", params={"cload": "2p"}, simulator="ngspice")
    assert slow.cached is False
    assert runs["n"] == 2
    assert "ss.cir" in slow.deck.read_text(encoding="utf-8")

    picked = simulate("dcop", save=["role:output"], simulator="ngspice")
    assert runs["n"] == 3
    assert ".save v(out)" in picked.deck.read_text(encoding="utf-8")
    assert picked.op is not None
    assert picked.op["role:output"] == pytest.approx(0.6)


def test_failed_sim_is_not_a_cache_hit(tmp_path: Path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.chdir(root)
    runs = {"n": 0}

    def _fail(self, rendered, work_dir):
        del self, rendered
        runs["n"] += 1
        raw = Path(work_dir) / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        (raw / "dcop.raw").write_bytes(b"partial")
        return {
            "ok": False,
            "returncode": 1,
            "log": "fatal error in ngspice: boom",
            "raw_dir": raw,
        }

    monkeypatch.setattr(NgspiceSimulator, "run", _fail)
    with pytest.raises(AverifError, match="boom"):
        simulate("dcop", simulator="ngspice")
    with pytest.raises(AverifError, match="boom"):
        simulate("dcop", simulator="ngspice")
    assert runs["n"] == 2


def test_fake_refuses_a_project_without_a_model(tmp_path: Path, monkeypatch):
    root = _project(tmp_path)
    text = (root / "project.toml").read_text(encoding="utf-8")
    text = text.replace('[simulator.fake]\nmodel = "ota"\n', "")
    (root / "project.toml").write_text(text, encoding="utf-8")
    monkeypatch.chdir(root)
    with pytest.raises(PlanError, match="does not simulate this netlist"):
        simulate("dcop", simulator="fake")
    assert main(["sim", "--analysis", "dcop", "--sim", "fake"]) == 3


def test_unknown_parameter_and_missing_corner(tmp_path: Path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.chdir(root)
    with pytest.raises(PlanError, match="unknown parameter 'nope'") as caught:
        simulate("dcop", params={"nope": 1}, simulator="fake")
    message = str(caught.value)
    assert "add it under [parameters] in design.toml" in message
    assert "known:" not in message
    (root / "corners" / "tt.cir").unlink()
    with pytest.raises(PlanError, match="missing corner file"):
        simulate("dcop", simulator="ngspice")


def test_project_save_list_is_the_default(tmp_path: Path, monkeypatch):
    root = _project(tmp_path)
    text = (root / "project.toml").read_text(encoding="utf-8")
    text += '\n[simulation]\nsave = ["role:output"]\n'
    (root / "project.toml").write_text(text, encoding="utf-8")
    monkeypatch.chdir(root)
    runs = {"n": 0}
    monkeypatch.setattr(NgspiceSimulator, "run", _ok_run(runs))
    picked = simulate("dcop", simulator="ngspice")
    deck = picked.deck.read_text(encoding="utf-8")
    assert ".save v(out)" in deck
    assert ".save all" not in deck
    everything = simulate("dcop", save=["*"], simulator="ngspice")
    assert ".save all" in everything.deck.read_text(encoding="utf-8")


def test_new_invocation_names_are_unique_in_one_second(tmp_path: Path):
    import threading

    from averif.runner import new_invocation

    store = tmp_path / "store"
    barrier = threading.Barrier(8)
    found: list[Path] = []
    errors: list[BaseException] = []

    def _worker() -> None:
        try:
            barrier.wait()
            _name, path = new_invocation(store, "demo", "sim")
            found.append(path)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert len({path.resolve() for path in found}) == 8
    assert all(path.is_dir() for path in found)


def test_ngspice_rejects_spectre_bench(tmp_path: Path, monkeypatch):
    root = _project(tmp_path, spectre_bench=True)
    monkeypatch.chdir(root)
    with pytest.raises(PlanError, match="Spectre deck"):
        simulate("dcop", simulator="ngspice")
