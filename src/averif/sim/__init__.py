"""Simulator registry and adapter factory (fake, ngspice, spectre, custom)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable

from averif.errors import PlanError
from averif.sim.base import Simulator
from averif.sim.fake import FakeSimulator
from averif.sim.ngspice import NgspiceSimulator
from averif.sim.spectre import SpectreSimulator
from averif.sim.vacask import VacaskSimulator

if TYPE_CHECKING:
    from averif.config import ProjectConfig

AdapterFactory = Callable[["ProjectConfig | None", "Path | None"], Simulator]

_REGISTRY: dict[str, AdapterFactory] = {}


def register_simulator(name: str, factory: AdapterFactory) -> None:
    """Register a simulator adapter factory under ``name``."""
    key = str(name).strip().lower()
    if not key:
        raise ValueError("simulator name must be non-empty")
    _REGISTRY[key] = factory


def available_simulators() -> tuple[str, ...]:
    """Registered simulator names in registration order."""
    return tuple(_REGISTRY)


def create_adapter(
    name: str,
    config: ProjectConfig | None = None,
    *,
    store_root: Path | None = None,
) -> Simulator:
    """Instantiate a registered simulator adapter using optional project config."""
    key = str(name).strip().lower()
    if key not in _REGISTRY:
        known = ", ".join(sorted(_REGISTRY))
        raise PlanError(f"unknown simulator {name!r}; known: {known}")
    return _REGISTRY[key](config, store_root)


def _make_fake(config: ProjectConfig | None, _store_root: Path | None) -> Simulator:
    return FakeSimulator(model=config.fake_model if config is not None else None)


def _make_ngspice(config: ProjectConfig | None, _store_root: Path | None) -> Simulator:
    if config is None:
        return NgspiceSimulator()
    return NgspiceSimulator(
        binary=config.ngspice_binary,
        timeout_s=config.timeout_s,
        options=config.ngspice_options,
        num_threads=config.ngspice_num_threads,
        setup=config.simulator_setup,
        setup_dir=config.root,
    )


def _make_spectre(config: ProjectConfig | None, store_root: Path | None) -> Simulator:
    if config is None:
        ahdl = (store_root / "ahdlcmi") if store_root is not None else None
        return SpectreSimulator(ahdl_cache_dir=ahdl)
    root = store_root if store_root is not None else config.store_path
    return SpectreSimulator(
        binary=config.spectre_binary,
        timeout_s=config.timeout_s,
        ahdl_cache_dir=root / "ahdlcmi",
        options=config.spectre_options,
        rawfmt=config.spectre_rawfmt,
        verilog_a=config.spectre_verilog_a,
        setup=config.simulator_setup,
        setup_dir=config.root,
    )


def _make_vacask(config: ProjectConfig | None, _store_root: Path | None) -> Simulator:
    if config is None:
        return VacaskSimulator()
    return VacaskSimulator(
        binary=config.vacask_binary,
        timeout_s=config.timeout_s,
        options=config.vacask_options,
        num_threads=config.vacask_num_threads,
        blas_threads=config.vacask_blas_threads,
        setup=config.simulator_setup,
        setup_dir=config.root,
    )


register_simulator("fake", _make_fake)
register_simulator("ngspice", _make_ngspice)
register_simulator("spectre", _make_spectre)
register_simulator("vacask", _make_vacask)

__all__ = [
    "FakeSimulator",
    "NgspiceSimulator",
    "Simulator",
    "SpectreSimulator",
    "VacaskSimulator",
    "available_simulators",
    "create_adapter",
    "register_simulator",
]
