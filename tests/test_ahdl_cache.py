"""Shared Spectre ahdlSimDB cache across content-addressed sim dirs."""

from __future__ import annotations

from pathlib import Path

from averif.store.runs import (
    ahdl_simdb_name,
    drop_ahdl_simdb,
    harvest_ahdl_to_cache,
    seed_ahdl_from_cache,
)


def test_ahdl_simdb_name():
    assert ahdl_simdb_name("top.scs") == "top.ahdlSimDB"


def test_seed_and_harvest_roundtrip(tmp_path: Path):
    cache = tmp_path / "ahdlcmi"
    work_a = tmp_path / "sim_a"
    work_b = tmp_path / "sim_b"
    work_a.mkdir()
    work_b.mkdir()
    deck = "top.scs"

    assert seed_ahdl_from_cache(work_a, cache, deck) is False

    local = work_a / "top.ahdlSimDB"
    local.mkdir()
    (local / "Linux-64").mkdir()
    (local / "Linux-64" / "PSP103VA.so").write_bytes(b"fake-so")

    assert harvest_ahdl_to_cache(work_a, cache, deck) is True
    shared = cache / "top.ahdlSimDB"
    assert shared.is_dir()
    assert (shared / "Linux-64" / "PSP103VA.so").is_file()
    assert work_a.joinpath("top.ahdlSimDB").is_symlink()

    assert seed_ahdl_from_cache(work_b, cache, deck) is True
    assert work_b.joinpath("top.ahdlSimDB").is_symlink()
    assert work_b.joinpath("top.ahdlSimDB").resolve() == shared.resolve()

    # Second harvest is a no-op when only a symlink is present.
    assert harvest_ahdl_to_cache(work_b, cache, deck) is False

    assert drop_ahdl_simdb(work_b) == 1
    assert not work_b.joinpath("top.ahdlSimDB").exists()
    assert shared.is_dir()


def test_harvest_loser_replaces_local_with_symlink(tmp_path: Path):
    cache = tmp_path / "ahdlcmi"
    cache.mkdir()
    shared = cache / "top.ahdlSimDB"
    shared.mkdir()
    (shared / "win.so").write_bytes(b"winner")

    work = tmp_path / "loser"
    work.mkdir()
    local = work / "top.ahdlSimDB"
    local.mkdir()
    (local / "lose.so").write_bytes(b"loser")

    assert harvest_ahdl_to_cache(work, cache, "top.scs") is False
    assert work.joinpath("top.ahdlSimDB").is_symlink()
    assert (work / "top.ahdlSimDB" / "win.so").read_bytes() == b"winner"
