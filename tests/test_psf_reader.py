"""PSF reader: pip psf-parser + ascii fallback equivalence."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from averif.sim.psf import read_psf, read_psfascii


def _write_ascii_ac(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "HEADER",
                '"analysis type" "ac"',
                "TYPE",
                "SWEEP",
                '"freq" "sweep"',
                "TRACE",
                '"out" "volt"',
                "VALUE",
                '"freq" 1.0',
                '"out" (3.0 4.0)',
                '"freq" 10.0',
                '"out" (0.0 -1.0)',
                "END",
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_read_psf_matches_ascii_fallback(tmp_path: Path):
    path = tmp_path / "ac.ac"
    _write_ascii_ac(path)
    via_parser = read_psf(path)
    via_legacy = read_psfascii(path)
    assert set(via_parser) >= {"freq", "out", "out__phase_deg"}
    for key in via_legacy:
        assert np.allclose(via_parser[key], via_legacy[key], rtol=1e-12, atol=1e-12)
    assert via_parser["out"][0] == pytest.approx(5.0)
    assert via_parser["out__phase_deg"][0] == pytest.approx(np.angle(3 + 4j, deg=True))


def _minimal_spectre_paths(tmp_path: Path) -> tuple[Path, Path, Path]:
    tb = tmp_path / "tb.cir"
    tb.write_text("Vdd vdd 0 1.2\n", encoding="utf-8")
    dut = tmp_path / "dut.cir"
    dut.write_text(".subckt x a\n.ends\n", encoding="utf-8")
    corner = tmp_path / "tt.scs"
    corner.write_text("simulator lang=spectre\n", encoding="utf-8")
    return tb, dut, corner


@pytest.mark.parametrize("analysis", ["ac", "tran", "tran_strobe", "dcop", "stb"])
def test_spectre_render_puts_rawfmt_psfbin_in_simulator_options(tmp_path: Path, analysis: str):
    """Spectre only honors binary PSF when rawfmt=psfbin is on simulatorOptions."""
    from averif.sim.base import SimRequest
    from averif.sim.spectre import SpectreSimulator

    tb, dut, corner = _minimal_spectre_paths(tmp_path)
    templates = {
        "ac": ("ac.cir", ".ac dec 10 1 1G\n"),
        "tran": ("tran.cir", ".tran 1p {tstop}\n"),
        "tran_strobe": ("tran_strobe.cir", ".tran 1p {tstop}\n"),
        "stb": ("stb.scs", "stb stb start=1 stop=1G dec=10 probe=iprobe0\n"),
    }
    template = None
    if analysis in templates:
        name, content = templates[analysis]
        template = tmp_path / name
        template.write_text(content, encoding="utf-8")
    text = SpectreSimulator().render(
        SimRequest(
            analysis=analysis,
            testbench=tb,
            netlist=dut,
            corner_file=corner,
            params={"temperature": 27.0, "vcm": 0.6, "tstop": 1.5e-9},
            save=("role:output",),
            resolved={"role:output": "out"},
            corner="tt",
            analysis_template=template,
        )
    ).text
    options_lines = [line for line in text.splitlines() if line.startswith("simulatorOptions")]
    assert options_lines, "missing simulatorOptions in rendered deck"
    assert "rawfmt=psfbin" in options_lines[0]
    assert "rawfmt=psfascii" not in text
