"""Tests for `averif waves <CHECK>` resolution across fresh, cached, and chunked MC runs."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from averif.cli import main
from averif.errors import PlanError
from averif.waves import collect_check_waves, format_check_waves


def _write_fake_store(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    store = tmp_path / "store"
    inv1 = store / "invocations" / "20261223-100000_dut_run"
    inv2 = store / "invocations" / "20261223-110000_dut_run"
    inv1.mkdir(parents=True)
    inv2.mkdir(parents=True)

    work = inv1 / "waves" / "MC1" / "mc__mc001_002__tran"
    raw = work / "raw"
    raw.mkdir(parents=True)
    (work / "top.scs").write_text("// deck\n", encoding="utf-8")
    (work / "sim.log").write_text("ok\n", encoding="utf-8")
    (work / "meta.json").write_text(
        json.dumps({"status": "ok", "mc_chunk_start": 1, "mc_chunk_count": 2}),
        encoding="utf-8",
    )
    psf1 = raw / "mcAverif-001_tran.tran.tran"
    psf2 = raw / "mcAverif-002_tran.tran.tran"
    psf1.write_bytes(b"psf1")
    psf2.write_bytes(b"psf2")

    sim_hash = "ab" * 32
    (store / "sim_index.jsonl").write_text(
        json.dumps({"hash": sim_hash, "path": str(work.relative_to(store))}) + "\n",
        encoding="utf-8",
    )
    df = pd.DataFrame(
        [
            {"check": "MC1", "cond.corner": "mc", "cond.mc": 1, "status": "ok", "value": 0.62, "sims": [sim_hash]},
            {"check": "MC1", "cond.corner": "mc", "cond.mc": 2, "status": "ok", "value": 0.63, "sims": [sim_hash]},
        ]
    )
    df.to_parquet(inv1 / "results.parquet")
    # inv2 has empty waves/ (served entirely from cache)
    (inv2 / "waves").mkdir()
    df.to_parquet(inv2 / "results.parquet")
    return store, inv1, inv2, psf2


def test_collect_check_waves_resolves_cached_and_chunked_mc(tmp_path: Path):
    store, _inv1, inv2, psf2 = _write_fake_store(tmp_path)

    entries = collect_check_waves(inv2, "MC1", store_path=store)
    assert len(entries) == 2
    assert entries[0]["cached_from"] == "20261223-100000_dut_run"
    assert entries[0]["primary_wave"].endswith("mcAverif-001_tran.tran.tran")
    assert entries[1]["primary_wave"] == str(psf2.resolve())

    one = collect_check_waves(inv2, "MC1", store_path=store, mc=2)
    assert len(one) == 1
    assert format_check_waves(inv2, "MC1", one, raw_only=True) == str(psf2.resolve())

    human = format_check_waves(inv2, "MC1", one)
    assert "[cached from 20261223-100000_dut_run]" in human
    assert "mcAverif-002_tran.tran.tran" in human

    parsed = json.loads(format_check_waves(inv2, "MC1", one, as_json=True))
    assert parsed[0]["mc"] == 2
    assert parsed[0]["primary_wave"] == str(psf2.resolve())


def test_collect_check_waves_unknown_check_raises(tmp_path: Path):
    store, _inv1, inv2, _psf2 = _write_fake_store(tmp_path)
    with pytest.raises(PlanError, match="no check NOPE"):
        collect_check_waves(inv2, "NOPE", store_path=store)


def test_cli_waves_command(tmp_path: Path, monkeypatch, capsys):
    from averif.labels import set_label

    store, _inv1, inv2, psf2 = _write_fake_store(tmp_path)
    (tmp_path / "project.toml").write_text('[project]\nname = "demo"\n[store]\npath = "store"\n', encoding="utf-8")
    set_label(store, "latest", inv2, force=True)
    monkeypatch.chdir(tmp_path)

    rc = main(["waves", "MC1", "--mc", "2", "--raw"])
    assert rc == 0
    assert capsys.readouterr().out.strip() == str(psf2.resolve())
