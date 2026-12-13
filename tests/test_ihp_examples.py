"""Cross-engine correlation tests for the IHP SG13G2 examples.

Per-engine smoke runs for every example live in the parametrized matrix in
``tests/test_examples_smoke.py`` (``nox -s examples_ngspice`` /
``examples_spectre``). This file keeps only the genuinely dual-engine
assertions: the same smoke profile run on ngspice (OSDI) and Spectre (VA)
must agree numerically. Both marks are required, so these run only under
``nox -s all`` / ``nox -s spectre`` on a licensed machine, and skip when
either engine (or the compiled OSDI) is unavailable.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

import averif

_EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
_DEFAULT_OSDI_DIR = _EXAMPLES / "pdk" / "ihp_sg13g2" / "osdi"


def _has_osdi() -> bool:
    env_dir = os.environ.get("AVERIF_OSDI_DIR")
    osdi_dir = Path(env_dir) if env_dir else _DEFAULT_OSDI_DIR
    return osdi_dir.is_dir() and any(osdi_dir.glob("psp103*.osdi"))


_HAS_NGSPICE_OSDI = shutil.which("ngspice") is not None and _has_osdi()
_HAS_SPECTRE = shutil.which("spectre") is not None
_BOTH = pytest.mark.skipif(
    not (_HAS_NGSPICE_OSDI and _HAS_SPECTRE),
    reason="requires ngspice with compiled IHP OSDI and spectre",
)


def _check_map(scorecard: dict) -> dict[str, dict]:
    return {item["id"]: item for item in scorecard["checks"]}


@pytest.mark.ngspice
@pytest.mark.spectre
@_BOTH
def test_ihp_ota_basic_ngspice_vs_spectre(examples_workspace: dict[str, Path]):
    root = examples_workspace["ihp_ota_basic"]
    ng_c = _check_map(
        averif.run("ota_5t", root=root, profile="smoke", simulator="ngspice").scorecard
    )
    sp_c = _check_map(
        averif.run("ota_5t", root=root, profile="smoke", simulator="spectre").scorecard
    )
    assert sp_c["P1"]["value"] == pytest.approx(ng_c["P1"]["value"], rel=0.02)
    assert sp_c["OP1"]["value"] == pytest.approx(ng_c["OP1"]["value"], rel=0.02)
    assert abs(sp_c["S1"]["value"] - ng_c["S1"]["value"]) < 0.5


@pytest.mark.ngspice
@pytest.mark.spectre
@_BOTH
def test_ihp_comparator_adv_ngspice_vs_spectre(examples_workspace: dict[str, Path]):
    root = examples_workspace["ihp_comparator_adv"]
    ng_c = _check_map(
        averif.run(root=root, profile="smoke", corner="tt", simulator="ngspice").scorecard
    )
    sp_c = _check_map(
        averif.run(root=root, profile="smoke", corner="tt", simulator="spectre").scorecard
    )
    assert sp_c["C1"]["value"] == pytest.approx(ng_c["C1"]["value"], rel=0.15)


@pytest.mark.ngspice
@pytest.mark.spectre
@_BOTH
def test_ihp_pixel_fe_ngspice_vs_spectre(examples_workspace: dict[str, Path]):
    root = examples_workspace["ihp_pixel_fe"]
    ng_c = _check_map(
        averif.run(root=root, profile="smoke", corner="tt", simulator="ngspice").scorecard
    )
    sp_c = _check_map(
        averif.run(root=root, profile="smoke", corner="tt", simulator="spectre").scorecard
    )
    assert sp_c["P1"]["value"] == pytest.approx(ng_c["P1"]["value"], rel=0.05)
