"""Shared pytest setup: Spectre opt-in gate + isolated example workspaces.

Spectre is **opt-in only** (it needs a licensed installation): ``spectre``-marked
tests are skip-marked unless ``--with-spectre`` is passed or
``AVERIF_WITH_SPECTRE=1`` is set. The Nox sessions ``spectre``/``all``/
``examples_spectre`` pass the flag; bare ``nox`` (the CI default) and plain
``pytest`` never run a Spectre test, so no license can be burned accidentally.

Audit note: the ``tests/test_spectre_*.py`` files are deck-rendering and
synthetic-measure tests that need no binary and are deliberately unmarked
(they belong to the ``unit`` session); every test that launches the real
``spectre`` binary carries the ``spectre`` marker.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_EXAMPLES = _REPO / "examples"

EXAMPLE_NAMES = (
    "cmos_inverter",
    "ota_full_flow",
    "vacask_native",
    "ihp_ota_basic",
    "ihp_comparator_adv",
    "ihp_pixel_fe",
)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--with-spectre",
        action="store_true",
        default=False,
        help="run spectre-marked tests (opt-in; needs a licensed Spectre on PATH)",
    )


def _spectre_opted_in(config: pytest.Config) -> bool:
    if config.getoption("--with-spectre", default=False):
        return True
    return os.environ.get("AVERIF_WITH_SPECTRE", "").strip().lower() in ("1", "true", "yes", "on")


def _vacask_available() -> bool:
    from averif.sim.vacask import resolve_vacask_binary

    binary = resolve_vacask_binary("vacask")
    return Path(binary).is_file() or shutil.which(binary) is not None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if not _spectre_opted_in(config):
        skip_spectre = pytest.mark.skip(
            reason=(
                "Spectre is opt-in (needs a license): pass --with-spectre / "
                "AVERIF_WITH_SPECTRE=1, or use `nox -s spectre` / `nox -s all`"
            )
        )
        for item in items:
            if item.get_closest_marker("spectre") is not None:
                item.add_marker(skip_spectre)

    if not _vacask_available():
        skip_vacask = pytest.mark.skip(
            reason="vacask not found on PATH (install VACASK 0.4+ or run `averif doctor`)"
        )
        for item in items:
            if item.get_closest_marker("vacask") is not None:
                item.add_marker(skip_vacask)


@pytest.fixture(scope="session")
def examples_workspace(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Isolated copies of every runnable example, sharing one PDK symlink,
    one Spectre ``ahdlcmi/`` cache (PSP103VA compiles once per session) and
    one license-slot dir. Stores start empty; the real ``examples/`` trees
    are never polluted by test runs.
    """
    root = tmp_path_factory.mktemp("examples_workspace")
    (root / "pdk").symlink_to(_EXAMPLES / "pdk")
    shared_ahdl = root / "ahdlcmi"
    shared_ahdl.mkdir()
    shared_slots = root / "slots"
    shared_slots.mkdir()

    ignore = shutil.ignore_patterns("store", "reports", "__pycache__", "*.pyc")
    paths: dict[str, Path] = {}
    for name in EXAMPLE_NAMES:
        dest = root / name
        shutil.copytree(_EXAMPLES / name, dest, ignore=ignore)
        store_dir = dest / "store"
        store_dir.mkdir()
        (store_dir / "ahdlcmi").symlink_to(shared_ahdl)
        cfg_path = dest / "project.toml"
        text = cfg_path.read_text(encoding="utf-8")
        text = text.replace('slots_dir = "~/.averif/slots"', f'slots_dir = "{shared_slots.as_posix()}"')
        cfg_path.write_text(text, encoding="utf-8")
        paths[name] = dest
    return paths
