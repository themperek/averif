"""Named sim work dirs under waves/ and raw-first loading."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from averif.figures import FigureContext
from averif.measure import Wave
from averif.store.runs import RunStore
from averif.store.wave_links import (
    allocate_sim_dir,
    check_dir_name,
    wave_leaf,
)


def test_wave_leaf_and_check_dir():
    leaf = wave_leaf(
        analysis="tran_strobe",
        corner="ss",
        mc=None,
        axes={"overdrive": 0.01},
        extras={"vos": 0.001},
    )
    assert leaf.startswith("ss__")
    assert "overdrive_0.01" in leaf
    assert "vos_0.001" in leaf
    assert leaf.endswith("__tran_strobe")
    assert check_dir_name("C1") == "C1"
    assert check_dir_name("") == "_need"


def test_wave_leaf_mc_padded():
    leaf = wave_leaf(analysis="tran_strobe", corner="mc", mc=7, axes={"mc": 7})
    assert "mc007" in leaf


def test_wave_leaf_mc_chunk_range():
    leaf = wave_leaf(
        analysis="tran_autotrim",
        corner="mc",
        mc=7,
        axes={"mc": 7},
        mc_chunk_start=1,
        mc_chunk_count=25,
    )
    assert "mc001_025" in leaf
    assert "mc007" not in leaf


def test_wave_leaf_truncates_long_names_with_unique_hash():
    many_a = {f"param_long_name_{i:02d}": i * 1.25e-3 for i in range(15)}
    many_b = dict(many_a)
    many_b["param_long_name_14"] = 999.0
    leaf_a = wave_leaf(analysis="tran_autotrim", corner="mc", mc=1, axes=many_a)
    leaf_b = wave_leaf(analysis="tran_autotrim", corner="mc", mc=1, axes=many_b)
    assert len(leaf_a) <= 160
    assert len(leaf_b) <= 160
    assert leaf_a == wave_leaf(analysis="tran_autotrim", corner="mc", mc=1, axes=many_a)
    assert leaf_a != leaf_b


def test_allocate_sim_dir_nested(tmp_path: Path):
    waves = tmp_path / "inv" / "waves"
    dest = allocate_sim_dir(waves, sim_hash="ab" * 32, check_id="C1", leaf="tt__tran_strobe")
    assert dest == waves / "C1" / "tt__tran_strobe"
    assert dest.is_dir()
    assert not dest.is_symlink()
    assert (dest / ".sim_hash").read_text(encoding="utf-8").strip() == "ab" * 32
    again = allocate_sim_dir(waves, sim_hash="ab" * 32, check_id="C1", leaf="tt__tran_strobe")
    assert again == dest


def test_allocate_sim_dir_collision(tmp_path: Path):
    waves = tmp_path / "inv" / "waves"
    first = allocate_sim_dir(waves, sim_hash="aa" * 32, check_id="X", leaf="tt__tran")
    second = allocate_sim_dir(waves, sim_hash="bb" * 32, check_id="X", leaf="tt__tran")
    assert first.name == "tt__tran"
    assert second.name.startswith("tt__tran__")


def test_prepare_writes_waves_and_sim_index(tmp_path: Path):
    store_root = tmp_path / "store"
    inv = store_root / "invocations" / "run1"
    waves = inv / "waves"
    sim_hash = "cd" * 32
    work = allocate_sim_dir(waves, sim_hash=sim_hash, check_id="O1", leaf="tt__ac_op")
    store = RunStore(store_root)
    record = store.prepare(
        sim_hash,
        work_dir=work,
        deck_name="top.scs",
        deck_text="// deck\n",
        inputs={},
        meta={"simulator": "spectre", "status": "ok", "save": ["role:out"], "resolved": {"role:out": "out"}},
    )
    assert record.path == work
    assert (work / "top.scs").is_file()
    assert (work / "raw").is_dir()
    lines = (store_root / "sim_index.jsonl").read_text(encoding="utf-8").splitlines()
    index = {item["hash"]: item["path"] for item in map(json.loads, lines)}
    assert sim_hash in index
    assert "waves/O1/tt__ac_op" in index[sim_hash]
    # A second process appending to the same store is visible on a miss.
    other = "ef" * 32
    RunStore(store_root)._write_location(other, work)
    assert store.record(other).path == work.resolve()
    assert not (store_root / "sims").exists()
    assert store.lookup(sim_hash) is None  # no raw yet
    (work / "raw" / "x.raw").write_text("x", encoding="utf-8")
    hit = store.lookup(sim_hash)
    assert hit is not None
    assert hit.path == work.resolve()
    # A run still writing raw/ (or one that failed) is not a cache hit.
    for status in ("running", "failed"):
        store.update_meta(record, status=status)
        assert store.lookup(sim_hash) is None
    store.update_meta(record, status="ok")
    assert store.lookup(sim_hash) is not None
    assert not list(work.glob(".meta.*.tmp"))


def test_empty_check_goes_under_need(tmp_path: Path):
    waves = tmp_path / "waves"
    dest = allocate_sim_dir(waves, sim_hash="dd" * 32, check_id="", leaf="tt__ac_op")
    assert dest == waves / "_need" / "tt__ac_op"


def test_figure_context_loads_from_waves_via_sim_index(tmp_path: Path, monkeypatch):
    store_root = tmp_path / "store"
    sim_hash = "ee" * 32
    work = store_root / "invocations" / "inv" / "waves" / "C1" / "tt__tran"
    raw = work / "raw"
    raw.mkdir(parents=True)
    meta = {
        "simulator": "spectre",
        "save": ["role:out"],
        "resolved": {"role:out": "out"},
    }
    (work / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (raw / "placeholder").write_text("x", encoding="utf-8")
    (store_root / "sim_index.jsonl").write_text(
        json.dumps({"hash": sim_hash, "path": str(work.relative_to(store_root))}) + "\n",
        encoding="utf-8",
    )

    t = np.linspace(0, 1e-9, 5)
    y = np.ones(5)

    def fake_dataset(self, raw_dir, save, resolved):  # noqa: ANN001
        assert Path(raw_dir).resolve() == raw.resolve()
        return {"role:out": Wave(t, y, None)}

    monkeypatch.setattr("averif.sim.spectre.SpectreSimulator.dataset", fake_dataset)

    inv = store_root / "invocations" / "inv"
    ctx = FigureContext(directory=inv, check_id="C1", store_path=store_root, engine_name="spectre")
    waves = ctx.load_waves(sim_hash)
    assert "role:out" in waves


def test_figure_context_missing_raw_raises(tmp_path: Path):
    inv = tmp_path / "inv"
    inv.mkdir()
    store = tmp_path / "store"
    store.mkdir()
    ctx = FigureContext(directory=inv, check_id="C1", store_path=store, engine_name="spectre")
    with pytest.raises(FileNotFoundError, match="missing store raw"):
        ctx.load_waves("ff" * 32)


def test_fake_run_creates_nested_wave_dirs(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AVERIF_SEQUENTIAL", "1")
    from averif.planner import LoadedProject
    from averif.runner import Engine, new_invocation

    root = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    loaded = LoadedProject(root)
    plan = loaded.plan("ota_5t", only=["P1"], corner="tt")
    plan.project.slots_dir = str(tmp_path / "slots")
    store = tmp_path / "store"
    _name, directory = new_invocation(store, plan.design.name, "run")
    engine = Engine(plan, directory, simulate=True, engine_name="fake")
    code = engine.execute()
    assert code in (0, 1, 2)

    waves = directory / "waves"
    assert list(waves.rglob("raw/waves.npz")), "expected nested raw/waves.npz"
    assert list(waves.rglob("meta.json")), "expected nested meta.json"
    assert (store / "sim_index.jsonl").is_file(), "expected sim_index.jsonl in store"
