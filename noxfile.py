"""Nox sessions for averif tests: ngspice by default, Spectre only on request.

Run from the repo root with the project venv interpreter:

    ./venv/bin/python -m pip install -e ".[dev]"   # pytest + nox into ./venv
    ./venv/bin/python -m nox              # ci (default): unit + ngspice + examples on ngspice
    ./venv/bin/python -m nox -s all       # everything, both engines (Spectre opt-in)
    ./venv/bin/python -m nox -s examples_ngspice
    ./venv/bin/python -m nox -s examples_spectre   # opt-in, needs a Spectre license

Nox is only a task runner here: every session uses ``venv_backend="none"``
and the interpreter that launched Nox (``sys.executable``, i.e. ``./venv``),
so no per-session ``.nox/`` venvs are created. Simulator binaries are taken
from ``PATH``; nothing site-specific belongs in this file.

Spectre never runs by default: bare ``nox`` selects ``-m "not spectre"`` and
``tests/conftest.py`` skip-marks ``spectre`` tests unless ``--with-spectre``
(or ``AVERIF_WITH_SPECTRE=1``) is given. That makes the GitHub CI
(ngspice-only, no license; ``.github/workflows/ci.yml``) structural rather
than a convention.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import nox

_ROOT = Path(__file__).resolve().parent
_DEFAULT_OSDI_DIR = _ROOT / "examples" / "pdk" / "ihp_sg13g2" / "osdi"

nox.options.sessions = ["ci"]


def _require_pytest(session: nox.Session) -> None:
    import importlib.util

    if importlib.util.find_spec("pytest") is None:
        session.error(
            f"pytest not found in {sys.executable}; "
            'install the dev extras into ./venv: ./venv/bin/python -m pip install -e ".[dev]"'
        )


def _has_osdi() -> bool:
    env_dir = os.environ.get("AVERIF_OSDI_DIR")
    osdi_dir = Path(env_dir) if env_dir else _DEFAULT_OSDI_DIR
    return osdi_dir.is_dir() and any(osdi_dir.glob("psp103*.osdi"))


def _require_ngspice(session: nox.Session) -> None:
    if shutil.which("ngspice") is None:
        session.error(
            "ngspice not found on PATH; install ngspice (see `averif doctor` for hints). "
            "Use `nox -s unit` for the simulator-free tests."
        )
    if not _has_osdi():
        session.error(
            "compiled IHP OSDI models not found (psp103*.osdi); they are built locally "
            "and gitignored. Compile them with the openvaf-r commands in "
            "examples/pdk/ihp_sg13g2/README.md (`averif doctor` prints them), "
            "or set AVERIF_OSDI_DIR. `ota_full_flow` and the templates do not need OSDI; "
            "use `nox -s unit` for the simulator-free tests."
        )


def _require_spectre(session: nox.Session) -> None:
    if shutil.which("spectre") is None:
        session.error(
            "spectre not found on PATH; Spectre sessions need a licensed Cadence "
            "installation. Use bare `nox` (ngspice) instead."
        )


def _require_vacask(session: nox.Session) -> None:
    from averif.sim.vacask import probe_vacask, resolve_vacask_binary

    binary = resolve_vacask_binary("vacask")
    if not Path(binary).is_file() and shutil.which(binary) is None:
        session.error(
            "vacask not found on PATH; install VACASK 0.4+ (see `averif doctor`). "
            "Use `nox -s unit` for simulator-free tests."
        )
    _ver, has_cadnip = probe_vacask(binary)
    if not has_cadnip:
        session.warn(
            f"vacask at {binary} was built without CADNIP_PARSERS=ON; "
            "only native .sim tests will run (portable .cir tests will skip)."
        )
    if not _has_osdi():
        session.warn(
            "compiled IHP OSDI models not found (psp103*.osdi); "
            "IHP PDK tests will skip (compile with openvaf-r per examples/pdk/ihp_sg13g2/README.md)."
        )


def _pytest(session: nox.Session, *args: str) -> None:
    _require_pytest(session)
    session.run(sys.executable, "-m", "pytest", *args, *session.posargs)


@nox.session(venv_backend="none")
def ci(session: nox.Session) -> None:
    """Default everything-except-Spectre/VACASK run: unit + ngspice + examples (CI)."""
    _require_ngspice(session)
    _pytest(session, "tests", "examples", "-m", "not spectre and not vacask")


@nox.session(venv_backend="none")
def unit(session: nox.Session) -> None:
    """Simulator-free tests only: synthetic, fake-engine, planner, deck rendering."""
    _pytest(session, "tests", "examples", "-m", "not ngspice and not spectre and not vacask")


@nox.session(venv_backend="none")
def ngspice(session: nox.Session) -> None:
    """All live ngspice tests (dual-marked correlation tests excluded)."""
    _require_ngspice(session)
    _pytest(session, "tests", "examples", "-m", "ngspice and not spectre and not vacask")


@nox.session(venv_backend="none")
def vacask(session: nox.Session) -> None:
    """All live VACASK tests (native .sim runs anywhere; .cir tests need Cadnip)."""
    _require_vacask(session)
    _pytest(session, "tests", "examples", "-m", "vacask and not spectre")


@nox.session(venv_backend="none")
def spectre(session: nox.Session) -> None:
    """All live Spectre tests + correlations. Opt-in only (needs a license)."""
    _require_spectre(session)
    _pytest(session, "tests", "examples", "-m", "spectre", "--with-spectre")


@nox.session(venv_backend="none")
def examples_ngspice(session: nox.Session) -> None:
    """Smoke-run every example on ngspice."""
    _require_ngspice(session)
    _pytest(
        session,
        "tests/test_examples_smoke.py",
        "tests/test_ihp_examples.py",
        "-m",
        "ngspice and not spectre and not vacask",
    )


@nox.session(venv_backend="none")
def examples_vacask(session: nox.Session) -> None:
    """Smoke-run every example on VACASK."""
    _require_vacask(session)
    _pytest(
        session,
        "tests/test_examples_smoke.py",
        "-m",
        "vacask and not spectre",
    )


@nox.session(venv_backend="none")
def examples_spectre(session: nox.Session) -> None:
    """Smoke-run every example on Spectre. Opt-in only (needs a license)."""
    _require_spectre(session)
    _pytest(
        session,
        "tests/test_examples_smoke.py",
        "tests/test_ihp_examples.py",
        "-m",
        "spectre and not ngspice",
        "--with-spectre",
    )


@nox.session(venv_backend="none")
def all(session: nox.Session) -> None:
    """Everything in one invocation: unit + all engines + correlations. Opt-in."""
    _require_ngspice(session)
    _require_vacask(session)
    _require_spectre(session)
    _pytest(session, "tests", "examples", "--with-spectre")
