"""Regression tests for bugs and architecture fixes in the refactoring plan."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from averif.errors import PlanError
from averif.figures import render_figures
from averif.measure import Context, measure
from averif.planner import LoadedProject
from averif.report import build_scorecard, scorecard_engine
from averif.spec import Check, lt
from averif.store.hashing import HashCache, atomic_write_text
from averif.store.runs import infer_store_root
from averif.store.table import write_results


def test_scorecard_engine_reads_provenance_engine():
    doc = build_scorecard(
        invocation="20261129-100000_rc_run",
        project="demo",
        design_name="rc",
        design_hash="abc123",
        parameters={"r": 1000.0},
        summarized=[],
        verdict="PASS",
        engine="ngspice",
        git_commit="deadbeef",
        git_dirty=False,
        n_simulated=1,
    )
    assert scorecard_engine(doc) == "ngspice"
    assert scorecard_engine({}) == "fake"


def test_infer_store_root_without_legacy_sims_dir(tmp_path: Path):
    store = tmp_path / "store"
    inv = store / "invocations" / "20261129-100000_rc_run"
    inv.mkdir(parents=True)
    (store / "sim_index.jsonl").write_text("", encoding="utf-8")
    assert infer_store_root(inv) == store


def test_render_figures_infers_store_root_from_invocations(tmp_path: Path):
    store = tmp_path / "store"
    inv = store / "invocations" / "20261129-100000_rc_run"
    inv.mkdir(parents=True)
    (store / "sim_index.jsonl").write_text("", encoding="utf-8")

    seen_store: list[Path | None] = []

    @measure(unit="V")
    def dummy(ctx: Context) -> float:
        return 1.0

    @dummy.figure(caption="Store probe")
    def _(df, limit, fig_ctx):
        seen_store.append(fig_ctx.store_path)
        return None

    write_results(
        inv / "results.parquet",
        [
            {
                "check": "C1",
                "measure": "dummy",
                "measure_hash": "h",
                "status": "ok",
                "value": 1.0,
                "reason": "",
                "sims": [],
                "marks": [],
                "corner": "nominal",
                "mc": None,
                "axes": {},
                "unit": "V",
            }
        ],
        {
            "invocation": inv.name,
            "design": "rc",
            "design_hash": "h",
            "git_commit": "",
            "git_dirty": False,
            "created": "2026-11-29T00:00:00Z",
        },
    )
    check = Check(id="C1", text="dummy", measure=dummy, limit=lt("2 V"))
    render_figures(inv, checks=[check], results_path=inv / "results.parquet")
    assert seen_store == [store]


def test_atomic_write_and_hash_cache_save(tmp_path: Path):
    target = tmp_path / "sub" / "file.txt"
    atomic_write_text(target, "hello\n")
    assert target.read_text(encoding="utf-8") == "hello\n"

    src = tmp_path / "net.cir"
    src.write_text("* net\n", encoding="utf-8")
    cache_path = tmp_path / "hashes.json"
    cache = HashCache(cache_path)
    digest = cache.file_sha256(src)
    cache.save()
    reloaded = HashCache(cache_path)
    assert reloaded.file_sha256(src) == digest


def test_load_spec_module_isolates_sys_path_and_measures(tmp_path: Path):
    def _make_project(parent: Path, value: float) -> Path:
        root = parent / "proj"
        (root / "dut").mkdir(parents=True)
        (root / "tb").mkdir(parents=True)
        (root / "dut" / "dut.cir").write_text(".subckt d a b\nR1 a b 1k\n.ends\n", encoding="utf-8")
        (root / "tb" / "tb.cir").write_text("Xd in out d\n", encoding="utf-8")
        (root / "project.toml").write_text('[project]\nname = "p"\n', encoding="utf-8")
        (root / "design.toml").write_text(
            'name = "d"\nnetlist = "dut/dut.cir"\n'
            '[testbenches]\ntb = "tb/tb.cir"\n'
            '[analyses]\nac = "tb"\n'
            '[roles]\nout = "out"\n'
            '[parameters]\nr = "1k"\n',
            encoding="utf-8",
        )
        (root / "measures.py").write_text(
            f"from averif import Context, measure\n"
            f"@measure(unit='V')\n"
            f"def m(ctx: Context) -> float:\n"
            f"    return {value}\n",
            encoding="utf-8",
        )
        (root / "spec.py").write_text(
            "from averif import Spec, lt\n"
            "from measures import m\n"
            "spec = Spec('s')\n"
            "spec.check(id='C1', text='t', measure=m, limit=lt('10 V'))\n",
            encoding="utf-8",
        )
        return root

    p1 = _make_project(tmp_path / "a", 1.0)
    p2 = _make_project(tmp_path / "b", 2.0)

    before_path = list(sys.path)
    before_measures = sys.modules.get("measures")
    lp1 = LoadedProject(p1)
    lp2 = LoadedProject(p2)
    assert sys.path == before_path
    assert sys.modules.get("measures") is before_measures
    assert lp1.spec.checks[0].measure(None) == 1.0
    assert lp2.spec.checks[0].measure(None) == 2.0


def test_context_sim_tb_routing_and_rejects_unimplemented_args(tmp_path: Path):
    (tmp_path / "dut").mkdir()
    (tmp_path / "tb").mkdir()
    (tmp_path / "dut" / "dut.cir").write_text(".subckt d a b\nR1 a b 1k\n.ends\n", encoding="utf-8")
    (tmp_path / "tb" / "a.cir").write_text("Xd in out d\n", encoding="utf-8")
    (tmp_path / "tb" / "b.cir").write_text("Xd in out d\n", encoding="utf-8")
    (tmp_path / "project.toml").write_text('[project]\nname = "p"\n', encoding="utf-8")
    (tmp_path / "design.toml").write_text(
        'name = "d"\nnetlist = "dut/dut.cir"\n'
        '[testbenches]\ntb_a = "tb/a.cir"\ntb_b = "tb/b.cir"\n'
        '[analyses]\nac = "tb_a"\n'
        '[roles]\nout = "out"\n'
        '[parameters]\nr = "1k"\n',
        encoding="utf-8",
    )
    (tmp_path / "spec.py").write_text(
        "from averif import Context, Spec, lt, measure\n"
        "@measure(unit='V')\n"
        "def m(ctx: Context) -> float:\n"
        "    run = ctx.sim('ac', tb='tb_b', save=['role:out'])\n"
        "    return run.wave('role:out').value_at(t=0)\n"
        "spec = Spec('s')\n"
        "spec.check(id='C1', text='t', measure=m, limit=lt('10 V'))\n",
        encoding="utf-8",
    )
    plan = LoadedProject(tmp_path).plan("d")
    sim = plan.traces["C1"][0][1].sims[0]
    assert sim.testbench_key == "tb_b"
    assert sim.testbench.endswith("b.cir")

    ctx = Context(mode="trace", params={})
    with pytest.raises(PlanError, match="extra"):
        ctx.sim("ac", save=["out"], extra=["foo"])
    with pytest.raises(PlanError, match="files"):
        ctx.sim("ac", save=["out"], files={"pwl": "a.txt"})


def test_ngspice_discovers_arbitrary_osdi_and_options(tmp_path: Path):
    from averif.sim.base import SimRequest
    from averif.sim.ngspice import NgspiceSimulator

    tb = tmp_path / "tb.cir"
    tb.write_text("Vdd vdd 0 1.2\n", encoding="utf-8")
    dut = tmp_path / "dut.cir"
    dut.write_text(".subckt x a\n.ends\n", encoding="utf-8")
    corner = tmp_path / "tt.cir"
    corner.write_text("* corner\n", encoding="utf-8")
    osdi = tmp_path / "osdi"
    osdi.mkdir()
    custom_osdi = osdi / "bsimcmg.osdi"
    custom_osdi.write_bytes(b"osdi")

    sim = NgspiceSimulator(options={"reltol": "1e-5", "abstol": "1e-13"})
    rendered = sim.render(
        SimRequest(
            analysis="dcop",
            testbench=tb,
            netlist=dut,
            corner_file=corner,
            params={"temperature": 27.0},
            save=("vdd",),
            resolved={"vdd": "vdd"},
            corner="tt",
        )
    )
    assert f"pre_osdi {custom_osdi.resolve()}" in rendered.text
    assert ".option abstol=1e-13 reltol=1e-5" in rendered.text


def test_spectre_honors_config_options_and_rawfmt(tmp_path: Path):
    from averif.config import load_project_config
    from averif.sim import create_adapter
    from averif.sim.base import SimRequest

    (tmp_path / "project.toml").write_text(
        '[project]\nname = "demo"\n'
        '[simulator.spectre]\nrawfmt = "psfascii"\n'
        'options = { reltol = "1e-5", iabstol = "1e-13" }\n',
        encoding="utf-8",
    )
    cfg = load_project_config(tmp_path)
    adapter = create_adapter("spectre", cfg)
    tb = tmp_path / "tb.cir"
    tb.write_text("Vdd vdd 0 1.2\n", encoding="utf-8")
    dut = tmp_path / "dut.cir"
    dut.write_text(".subckt x a\n.ends\n", encoding="utf-8")
    rendered = adapter.render(
        SimRequest(
            analysis="dcop",
            testbench=tb,
            netlist=dut,
            corner_file=None,
            params={"temperature": 27.0},
            save=("vdd",),
            resolved={"vdd": "vdd"},
            corner="nominal",
        )
    )
    assert "reltol=1e-5" in rendered.text
    assert "iabstol=1e-13" in rendered.text
    # rawfmt is output plumbing stated on simulatorOptions (Spectre only
    # honors the format there); the configured value must reach the deck.
    assert "rawfmt=psfascii" in rendered.text
    assert adapter.rawfmt == "psfascii"


@pytest.mark.parametrize("value", ["-1", "1.5", "true", '"600"'])
def test_invalid_simulator_timeout(tmp_path: Path, value: str):
    from averif.config import load_project_config
    from averif.errors import ConfigError

    (tmp_path / "project.toml").write_text(
        f'[project]\nname = "test"\n[simulator]\ntimeout = {value}\n'
    )
    with pytest.raises(ConfigError, match=r"simulator\.timeout"):
        load_project_config(tmp_path)


@pytest.mark.parametrize("sim", ["ngspice", "spectre"])
@pytest.mark.parametrize("setting, seconds", [("", 600), ("timeout = 1200", 1200), ("timeout = 0", None)])
def test_simulator_timeout(tmp_path: Path, monkeypatch, sim, setting, seconds):
    from unittest.mock import Mock

    from averif.config import load_project_config
    from averif.sim import create_adapter
    from averif.sim.base import Rendered

    (tmp_path / "project.toml").write_text(
        f'[project]\nname = "test"\n[simulator]\n{setting}\n'
    )
    adapter = create_adapter(sim, load_project_config(tmp_path))
    monkeypatch.setenv("AVERIF_SPECTRE_LICENSE_WAIT", "45")
    monkeypatch.setattr("shutil.which", lambda binary: binary)
    launch = Mock(return_value=(124, "timed out"))
    monkeypatch.setattr(f"averif.sim.{sim}.run_sim_process", launch)
    result = adapter.run(Rendered(text="", filename="tb.cir"), tmp_path)
    assert result["returncode"] == 124
    if sim == "spectre":
        cmd = launch.call_args.args[0]
        assert cmd[cmd.index("+lqtimeout") + 1] == "45"
        if seconds is not None:
            seconds += 45
    assert launch.call_args.kwargs["timeout"] == seconds


@pytest.mark.parametrize("setting", [
    'license_check = " "', 'license_check = ["script"]', "license_check_timeout = 0",
    "license_check_timeout = -1", "license_check_timeout = true", "license_check_timeout = 1.5",
])
def test_invalid_license_check(tmp_path: Path, setting: str):
    from averif.config import load_project_config
    from averif.errors import ConfigError

    (tmp_path / "project.toml").write_text(f'[project]\nname = "test"\n[simulator.spectre]\n{setting}\n')
    with pytest.raises(ConfigError, match="license_check"):
        load_project_config(tmp_path)


def test_license_check_is_opt_in_and_spectre_only(tmp_path: Path):
    from averif.config import load_project_config
    from averif.executor.license import LicenseCheck

    path = tmp_path / "project.toml"
    path.write_text('[project]\nname = "test"\n')
    assert LicenseCheck.for_simulator(load_project_config(tmp_path), "spectre") is None
    path.write_text(path.read_text() + '[simulator.spectre]\nlicense_check = "./check license.sh"\n')
    config = load_project_config(tmp_path)
    assert LicenseCheck.for_simulator(config, "ngspice") is None
    assert LicenseCheck.for_simulator(config, "fake") is None
    assert LicenseCheck.for_simulator(config, "spectre") == LicenseCheck(
        tmp_path / "check license.sh", tmp_path, 1800
    )


def test_config_and_design_reject_unknown_keys(tmp_path: Path):
    from averif.config import load_project_config
    from averif.design import load_design
    from averif.errors import ConfigError

    (tmp_path / "project.toml").write_text('[project]\nname = "demo"\n[simulators]\ndefault = "ngspice"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="simulators"):
        load_project_config(tmp_path)

    (tmp_path / "dut.cir").write_text(".subckt d a\n.ends\n", encoding="utf-8")
    (tmp_path / "design.toml").write_text(
        'name = "d"\nnetlist = "dut.cir"\nunknown_field = 1\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="unknown_field"):
        load_design(tmp_path)


def test_register_custom_simulator_and_fake_protocol(tmp_path: Path):
    from averif import sim as sim_pkg
    from averif.sim import available_simulators, create_adapter, register_simulator
    from averif.sim.base import SimRequest

    class _DummySim:
        name = "dummy"
        version_tag = "dummy-1"

        def version(self) -> str:
            return "dummy-1"

        def check_supported(self, request: SimRequest) -> None:
            return None

        def render(self, request: SimRequest):
            raise NotImplementedError

        def run(self, rendered, work_dir: Path):
            raise NotImplementedError

        def list_signals(self, raw_dir: Path) -> list[str]:
            return []

        def dataset(self, raw_dir: Path, save, resolved):
            return {}

    try:
        register_simulator("dummy", lambda _cfg, _store: _DummySim())
        assert "dummy" in available_simulators()
        assert create_adapter("dummy").name == "dummy"
    finally:
        sim_pkg._REGISTRY.pop("dummy", None)

    fake_sim = create_adapter("fake")
    fake_sim.model = "ota"  # type: ignore[attr-defined]
    req = SimRequest(
        analysis="dcop",
        testbench=tmp_path / "tb.cir",
        netlist=tmp_path / "dut.cir",
        corner_file=None,
        params={"ibias": 20e-6, "temperature": 27.0},
        save=("role:supply",),
        resolved={"role:supply": "Vdd:p"},
        corner="tt",
    )
    rendered = fake_sim.render(req)
    out = fake_sim.run(rendered, tmp_path / "work")
    assert out["ok"] is True
    assert fake_sim.list_signals(out["raw_dir"]) == ["role:supply"]
    waves = fake_sim.dataset(out["raw_dir"], ("*",), {})
    assert "role:supply" in waves


def test_sequential_mode_matches_parallel_verdict_and_results(tmp_path: Path, monkeypatch, capsys):
    from averif.planner import LoadedProject
    from averif.report import load_scorecard
    from averif.runner import Engine, new_invocation

    root = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    loaded = LoadedProject(root)

    def _run(seq: str):
        monkeypatch.setenv("AVERIF_SEQUENTIAL", seq)
        plan = loaded.plan("ota_5t", only=["P1", "S1"], corner="tt")
        plan.project.slots_dir = str(tmp_path / f"slots_{seq}")
        store = tmp_path / f"store_{seq}"
        _name, inv = new_invocation(store, plan.design.name, "run")
        engine = Engine(plan, inv, simulate=True, engine_name="fake")
        code = engine.execute()
        out = capsys.readouterr().out
        return code, out, load_scorecard(inv)

    c_par, out_par, sc_par = _run("0")
    c_seq, out_seq, sc_seq = _run("1")
    assert c_seq == c_par
    assert "fake engine, synthetic data" in out_seq
    assert "fake engine, synthetic data" in out_par
    assert sc_seq["verdict"] == sc_par["verdict"]
    assert [c["id"] for c in sc_seq["checks"]] == [c["id"] for c in sc_par["checks"]]


@pytest.mark.parametrize("parallel", [False, True])
def test_shared_measure_records_each_check_once(tmp_path: Path, monkeypatch, parallel):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from averif.checks import aggregate_checks
    from averif.runner import Engine, new_invocation

    root = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    plan = LoadedProject(root).plan("ota_5t", only=["P1"], corner="tt")
    plan.project.slots_dir = str(tmp_path / "slots")
    _, inv = new_invocation(tmp_path / "store", plan.design.name, "run")
    engine = Engine(plan, inv, simulate=True, engine_name="fake")
    cond = plan.conditions["P1"][0]
    joined = threading.Event()
    calls = 0

    @measure(unit="V")
    def voltage(ctx: Context) -> float:
        nonlocal calls
        calls += 1
        if parallel and not joined.wait(timeout=5):
            raise RuntimeError("second check never joined the in-flight evaluation")
        return 1.0

    checks = [
        Check(id="A", text="target", measure=voltage, limit=lt("0.5 V")),
        Check(id="B", text="maximum", measure=voltage, limit=lt("2 V")),
    ]

    def evaluate(check_id):
        return engine.evaluate(voltage, cond, {}, check_id)

    if parallel:
        claim = engine._eval_flight.claim

        def notify_waiter(key, cached):
            state, token = claim(key, cached)
            if state == "wait":
                joined.set()
            return state, token

        monkeypatch.setattr(engine._eval_flight, "claim", notify_waiter)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(evaluate, ["A", "B"]))
        assert joined.is_set()
    else:
        results = [evaluate("A"), evaluate("B")]

    assert [row["check"] for row in results] == ["A", "B"]
    for check_id in ("A", "", ""):
        assert evaluate(check_id)["check"] == check_id
    assert calls == 1
    assert sorted(row["check"] for row in engine.rows) == ["", "A", "B"]
    summary = aggregate_checks(checks, engine.rows)
    assert {s["id"]: (s["status"], s["n_points"]) for s in summary} == {"A": ("FAIL", 1), "B": ("PASS", 1)}


@pytest.mark.parametrize("sequential,finalize", [("1", True), ("0", False)])
def test_missing_planned_corner_cannot_pass(tmp_path: Path, monkeypatch, sequential, finalize):
    from dataclasses import replace

    from averif.checks import aggregate_checks, verdict_of
    from averif.executor.scheduler import run_scheduler
    from averif.runner import Engine, new_invocation

    monkeypatch.setenv("AVERIF_SEQUENTIAL", sequential)
    root = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    plan = LoadedProject(root).plan("ota_5t", only=["P1"], corner="tt")
    plan.project.slots_dir = str(tmp_path / "slots")
    tt = plan.conditions["P1"][0]
    plan.conditions["P1"] = [tt, replace(tt, corner="ss")]

    @measure(unit="V")
    def voltage(ctx: Context) -> float:
        return 1.0

    plan.checks = [Check(id="P1", text="maximum", measure=voltage, limit=lt("2 V"))]
    _, inv = new_invocation(tmp_path / "store", plan.design.name, "run")
    engine = Engine(plan, inv, simulate=True, engine_name="fake", write_outputs=False)
    evaluate = engine.evaluate

    def skip_ss(fn, cond, static, check_id):
        if cond.corner != "ss":
            return evaluate(fn, cond, static, check_id)

    monkeypatch.setattr(engine, "evaluate", skip_ss)
    code = run_scheduler(engine, finalize=finalize)
    if finalize:
        assert code == 2
    summary = aggregate_checks(plan.checks, engine.rows)
    assert verdict_of(plan.checks, summary) == "INCOMPLETE"
    assert summary[0]["n_points"] == 2
    assert summary[0]["n_bad"] == 1
    assert summary[0]["reason"] == "Missing result for planned condition"
    assert [(r["corner"], r["status"]) for r in engine.rows] == [("tt", "ok"), ("ss", "not_evaluated")]


def test_single_flight_deduplicates_concurrent_callers():
    import threading
    import time

    from averif.executor.sim_runner import SingleFlight

    flight: SingleFlight[str, int] = SingleFlight()
    cache: dict[str, int] = {}
    calls = 0
    results: list[int] = []
    barrier = threading.Barrier(4)

    def worker() -> None:
        nonlocal calls
        barrier.wait()
        state, token = flight.claim("k", lambda: cache.get("k"))
        if state == "hit":
            assert isinstance(token, int)
            results.append(token)
            return
        if state == "wait":
            assert isinstance(token, threading.Event)
            token.wait()
            results.append(cache["k"])
            return
        try:
            time.sleep(0.02)
            calls += 1
            cache["k"] = 42
            results.append(42)
        finally:
            flight.release("k")

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert calls == 1
    assert results == [42, 42, 42, 42]


def test_sweep_preserves_base_parameters_and_single_invocation_timer(tmp_path: Path, monkeypatch, capsys):
    from averif.executor.events import count_events
    from averif.report import load_scorecard
    from averif.sweep import run_sweep
    from averif.testing import load_project_for_test

    root = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    loaded = load_project_for_test(root)
    monkeypatch.setattr(loaded.config, "store_path", tmp_path / "store")
    monkeypatch.setattr(loaded.config, "slots_dir", str(tmp_path / "slots"))
    (tmp_path / "store").mkdir(parents=True)

    base_design = loaded.plan("ota_5t").design
    base_ibias = base_design.parameters["ibias"]

    directory, code = run_sweep(
        loaded,
        "ota_5t",
        varies=["ibias=10u:30u:3"],
        only=["P1"],
        corner="tt",
        sets={"vdd": "1.15"},
        sim="fake",
    )
    assert code in (0, 1, 2)
    out = capsys.readouterr().out
    assert "fake engine, synthetic data" in out

    sc = load_scorecard(directory)
    # Base design params preserve base default ibias (NOT last grid point 30u) + base --set vdd.
    assert sc["design"]["parameters"]["ibias"] == pytest.approx(base_ibias)
    assert sc["design"]["parameters"]["vdd"] == pytest.approx(1.15)
    assert sc["provenance"]["filter"]["set"] == {"vdd": 1.15}
    assert sc["provenance"]["filter"]["vary"] == ["ibias=10u:30u:3"]
    assert count_events(directory / "events.jsonl", "invocation_started") == 1
    assert count_events(directory / "events.jsonl", "invocation_finished") == 1
    md = (directory / "scorecard.md").read_text(encoding="utf-8")
    assert "defaults / last overrides" not in md


def test_public_python_api_and_figure_context_waves_for(tmp_path: Path, monkeypatch):
    import shutil

    import pandas as pd

    import averif
    from averif.figures import FigureContext

    src = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    (tmp_path / "pdk").symlink_to((src.parent / "pdk").resolve())
    proj = tmp_path / "ota_copy"
    shutil.copytree(src, proj, ignore=shutil.ignore_patterns("store", "__pycache__", "*.pyc"))
    cfg_path = proj / "project.toml"
    text = cfg_path.read_text(encoding="utf-8")
    text = text.replace('path = "store"', f'path = "{(tmp_path / "store").as_posix()}"')
    text = text.replace('slots_dir = "/tmp/averif-slots"', f'slots_dir = "{(tmp_path / "slots").as_posix()}"')
    cfg_path.write_text(text, encoding="utf-8")

    built = averif.plan("ota_5t", root=proj, only=["P1"], corner="tt")
    assert built.check_ids == ["P1"]

    run_res = averif.run("ota_5t", root=proj, only=["P1"], corner="tt", simulator="fake")
    assert run_res.invocation.is_dir()
    assert run_res.verdict in ("PASS", "FAIL", "NOT_EVALUATED")
    assert run_res.scorecard["checks"][0]["id"] == "P1"

    frame = pd.read_parquet(run_res.invocation / "results.parquet")
    ctx = FigureContext(
        directory=run_res.invocation,
        check_id="P1",
        store_path=tmp_path / "store",
        engine_name="fake",
    )
    row = frame.iloc[0]
    assert len(ctx.sims_for(row)) >= 1
    waves = ctx.waves_for(row)
    assert "role:supply" in waves

    sim_res = averif.simulate("dcop", root=proj, design="ota_5t", corner="tt", simulator="fake")
    assert sim_res.waves

    sweep_res = averif.sweep(
        "ota_5t",
        root=proj,
        varies=["ibias=10u,20u"],
        only=["P1"],
        corner="tt",
        simulator="fake",
    )
    assert len(sweep_res.scorecard["sensitivity"]) == 2


def test_proposed_requirements_in_scorecards(tmp_path: Path):
    import yaml

    from averif.checks import aggregate_checks, verdict_of
    from averif.report import write_scorecard
    from averif.spec import Spec

    @measure(unit="V")
    def voltage(_ctx) -> float:
        return 1.2

    spec = Spec("Supply")
    spec.check(id="A", text="Target", measure=voltage, limit=lt("1.4 V"), status="proposed")
    spec.check(id="B", text="Stretch", measure=voltage, limit=lt("1.25 V"), status="proposed")
    spec.check(id="C", text="Maximum", measure=voltage, limit=lt("1.5 V"))
    rows = [
        {"check": check.id, "status": "ok", "value": value, "corner": corner, "axes": {}, "simulator": "fake"}
        for check in spec.checks
        for corner, value in [("ss", 1.2), ("ff", 1.3)]
    ]
    summary = aggregate_checks(spec.checks, rows)
    document = build_scorecard(
        invocation="inv", project="demo", design_name="supply", design_hash="abc",
        parameters={}, summarized=summary, verdict=verdict_of(spec.checks, summary),
        engine="fake", git_commit="", git_dirty=False, n_simulated=2,
    )
    write_scorecard(tmp_path, document)
    card = yaml.safe_load((tmp_path / "scorecard.yaml").read_text())
    assert card["verdict"] == "FAIL"
    assert card["counts"]["proposed"] == 2
    assert card["counts"]["total"] == 3
    assert [(c["requirement_status"], c["status"]) for c in card["checks"]] == [
        ("proposed", "PASS"), ("proposed", "FAIL"), ("confirmed", "PASS"),
    ]
    text = (tmp_path / "scorecard.md").read_text()
    assert "of which 2 proposed" in text
    assert "| **A** | **(proposed)** Target |" in text
    assert "| **B** | **(proposed)** Stretch |" in text
    assert "- **B** FAIL: **(proposed)** Stretch" in text
    assert "| **C** | Maximum |" in text


def test_informative_only_verdict_is_info():
    from averif.checks import aggregate_checks, exit_code, verdict_of
    from averif.spec import Spec

    @measure(unit="V")
    def node_v(_ctx) -> float:
        return 0.6

    spec = Spec("Informative only")
    spec.check(id="I1", text="Node voltage", measure=node_v, informative=True)
    spec.check(id="I2", text="Missing pulse", measure=node_v, informative=True)
    rows = [
        {"check": "I1", "status": "ok", "value": 0.6, "corner": "tt", "axes": {}, "simulator": "fake"},
        {"check": "I2", "status": "invalid", "value": None, "reason": "no edge", "corner": "tt", "axes": {}, "simulator": "fake"},
    ]
    summary = aggregate_checks(spec.checks, rows)
    verdict = verdict_of(spec.checks, summary)
    assert verdict == "INFO"
    assert exit_code(verdict) == 0


def test_in_range_limit_never_false_passes_on_low_corner():
    from averif.checks import aggregate_checks
    from averif.measure import measure
    from averif.spec import Spec, in_range

    @measure(unit="V")
    def vref(_ctx) -> float:
        return 1.2

    spec = Spec("Bandgap")
    spec.check(id="V1", text="Vref in [1.18, 1.22] V", measure=vref, limit=in_range("1.18 V", "1.22 V"))
    rows = [
        {"check": "V1", "status": "ok", "value": 0.95, "corner": "ss", "axes": {}, "simulator": "ngspice"},
        {"check": "V1", "status": "ok", "value": 1.20, "corner": "ff", "axes": {}, "simulator": "ngspice"},
    ]
    summarized = aggregate_checks(spec.checks, rows)
    assert summarized[0]["status"] == "FAIL"
    assert summarized[0]["value"] == pytest.approx(0.95)
    assert summarized[0]["worst_condition"]["corner"] == "ss"




