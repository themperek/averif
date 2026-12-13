"""Content-addressed store hashing basics."""

from pathlib import Path

from averif.store.hashing import HashCache, collect_input_files, find_includes, simulation_hash


def test_find_includes_spice_and_spectre():
    text = """
    include "tt.scs"
    ahdl_include "verilog-a/psp103/psp103.va"
    .include "dut.cir"
    .lib 'cornerMOSlv.lib' mos_tt
    """
    found = find_includes(text)
    assert "tt.scs" in found
    assert "verilog-a/psp103/psp103.va" in found
    assert "dut.cir" in found
    assert "cornerMOSlv.lib" in found


def test_simulation_hash_stable(tmp_path: Path):
    deck = "simulator lang=spectre\ninclude \"a.scs\"\n"
    a = tmp_path / "a.scs"
    a.write_text("model x psp103 type=n\n", encoding="utf-8")
    cache = HashCache(tmp_path / "hashes.json")
    files = collect_input_files(deck, tmp_path, seed_files=[a])
    inputs = {str(path.name): cache.file_sha256(path) for path in files}
    h1 = simulation_hash(
        deck_text=deck,
        input_hashes=inputs,
        simulator="spectre",
        simulator_version="1",
        version_tag="t",
    )
    h2 = simulation_hash(
        deck_text=deck,
        input_hashes=inputs,
        simulator="spectre",
        simulator_version="1",
        version_tag="t",
    )
    assert h1 == h2
    assert len(h1) == 64
