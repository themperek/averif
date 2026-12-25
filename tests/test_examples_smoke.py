"""Example smoke matrix: every runnable example, both engines, smoke profile only.

Parametrized over (example, simulator); the simulator is the pytest mark, so
``nox -s examples_ngspice`` selects the ngspice half and
``nox -s examples_spectre`` the Spectre half (opt-in, see tests/conftest.py).
Signoff/opt/MC sweeps stay in ``tests/test_full_flow.py``.

Assertions are honest about known model limits: checks that are expected to
evaluate but may legitimately FAIL (OTA ``S1`` gain limit vs calibrated SG13G2
models) must be evaluated with a plausible value — never ``not_evaluated``,
and limits in ``spec.py`` are not weakened to make them pass.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import averif
from averif.report import scorecard_engine
from averif.sim.vacask import probe_vacask, resolve_vacask_binary

_EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
_DEFAULT_OSDI_DIR = _EXAMPLES / "pdk" / "ihp_sg13g2" / "osdi"


def _has_osdi() -> bool:
    env_dir = os.environ.get("AVERIF_OSDI_DIR")
    osdi_dir = Path(env_dir) if env_dir else _DEFAULT_OSDI_DIR
    return osdi_dir.is_dir() and any(osdi_dir.glob("psp103*.osdi"))


_HAS_NGSPICE = shutil.which("ngspice") is not None
_VACASK_BIN = resolve_vacask_binary()
_HAS_VACASK = Path(_VACASK_BIN).is_file() or shutil.which(_VACASK_BIN) is not None
_HAS_VACASK_CADNIP = _HAS_VACASK and probe_vacask(_VACASK_BIN)[1]
_HAS_SPECTRE = shutil.which("spectre") is not None
_HAS_OSDI = _has_osdi()


@dataclass(frozen=True)
class SmokeCase:
    example: str
    design: str | None
    corner: str
    needs_osdi: bool
    checks: frozenset[str]  # exact smoke check set when known, else required subset
    exact_checks: bool
    pass_checks: frozenset[str]
    may_fail_checks: frozenset[str] = field(default_factory=frozenset)
    bands: dict[str, tuple[float, float]] = field(default_factory=dict)
    expect_exit_zero: bool = True
    needs_cadnip: bool = True
    simulators: tuple[str, ...] = ("ngspice", "vacask", "spectre")


_CASES = [
    SmokeCase(
        example="cmos_inverter",
        design=None,
        corner="tt",
        needs_osdi=False,
        checks=frozenset({"T1", "T2", "T3"}),
        exact_checks=True,
        pass_checks=frozenset({"T1", "T2", "T3"}),
        bands={"T1": (30e-12, 100e-12), "T2": (30e-12, 100e-12), "T3": (20e-12, 100e-12)},
    ),
    SmokeCase(
        example="ota_full_flow",
        design="ota_5t",
        corner="tt",
        needs_osdi=False,
        checks=frozenset({"P1", "OP1", "G1"}),
        exact_checks=True,
        pass_checks=frozenset({"P1", "OP1", "G1"}),
    ),
    SmokeCase(
        example="vacask_native",
        design=None,
        corner="nominal",
        needs_osdi=False,
        needs_cadnip=False,
        simulators=("vacask",),
        checks=frozenset({"BW1", "PM1"}),
        exact_checks=True,
        pass_checks=frozenset({"BW1", "PM1"}),
        bands={"BW1": (1500.0, 1700.0), "PM1": (45.0, 95.0)},
    ),
    SmokeCase(
        example="ihp_ota_basic",
        design="ota_5t",
        corner="tt",
        needs_osdi=True,
        checks=frozenset({"S1", "P1", "OP1"}),
        exact_checks=True,
        pass_checks=frozenset({"P1", "OP1"}),
        may_fail_checks=frozenset({"S1"}),  # calibrated gain ~23 dB < 38 dB spec (known limit)
        bands={"S1": (15.0, 45.0), "OP1": (0.05, float("inf"))},
        expect_exit_zero=False,
    ),
    SmokeCase(
        example="ihp_comparator_adv",
        design=None,
        corner="tt",
        needs_osdi=True,
        checks=frozenset({"C1"}),
        exact_checks=False,
        pass_checks=frozenset({"C1"}),
        bands={"C1": (50e-12, 350e-12)},
    ),
    SmokeCase(
        example="ihp_pixel_fe",
        design=None,
        corner="tt",
        needs_osdi=True,
        checks=frozenset({"P1", "H1"}),
        exact_checks=False,
        pass_checks=frozenset({"P1", "H1"}),
    ),
]


def _params():
    for case in _CASES:
        for simulator in case.simulators:
            if simulator == "ngspice":
                available = _HAS_NGSPICE and (_HAS_OSDI if case.needs_osdi else True)
                reason = "ngspice or compiled IHP OSDI not available"
                marks = [pytest.mark.ngspice, pytest.mark.skipif(not available, reason=reason)]
            elif simulator == "vacask":
                cadnip_ok = _HAS_VACASK_CADNIP if case.needs_cadnip else True
                osdi_ok = _HAS_OSDI if case.needs_osdi else True
                available = _HAS_VACASK and cadnip_ok and osdi_ok
                reason = "vacask (with CADNIP/OSDI if required) not available"
                marks = [pytest.mark.vacask, pytest.mark.skipif(not available, reason=reason)]
            else:
                marks = [
                    pytest.mark.spectre,
                    pytest.mark.skipif(not _HAS_SPECTRE, reason="spectre not available"),
                ]
            yield pytest.param(case, simulator, marks=marks, id=f"{case.example}-{simulator}")


def _check_map(scorecard: dict) -> dict[str, dict]:
    return {item["id"]: item for item in scorecard["checks"]}


@pytest.mark.parametrize(("case", "simulator"), list(_params()))
def test_example_smoke(case: SmokeCase, simulator: str, examples_workspace: dict[str, Path]):
    res = averif.run(
        case.design,
        root=examples_workspace[case.example],
        profile="smoke",
        corner=case.corner,
        simulator=simulator,
    )
    if case.expect_exit_zero:
        assert res.exit_code == 0
    assert scorecard_engine(res.scorecard) == simulator
    assert not res.scorecard["provenance"].get("synthetic", False), "fake-engine run is not a smoke result"

    checks = _check_map(res.scorecard)
    if case.exact_checks:
        assert set(checks) == set(case.checks)
    else:
        assert set(case.checks) <= set(checks)

    for cid in case.pass_checks:
        assert checks[cid]["status"] == "PASS", f"{case.example}/{simulator} {cid}: {checks[cid]}"
    for cid in case.may_fail_checks:
        assert checks[cid]["status"] in ("PASS", "FAIL"), (
            f"{case.example}/{simulator} {cid} must be evaluated, got {checks[cid]}"
        )
    for cid, (lo, hi) in case.bands.items():
        assert lo < checks[cid]["value"] < hi, f"{case.example}/{simulator} {cid}: {checks[cid]}"
