"""Simulator protocol, SimRequest, Rendered, and shared helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Protocol

from averif.measure import SAVE_ALL_TOKENS, Wave, wants_save_all


def spectre_save_mode(save: Iterable[str]) -> str:
    """Return Spectre ``saveOptions`` mode: ``'all'``, ``'allpub'``, or ``'selected'``."""
    lowered = {str(token).lower() for token in save}
    if "*" in lowered or "all" in lowered:
        return "all"
    if "allpub" in lowered:
        return "allpub"
    return "selected"


def require_save_list(save: tuple[str, ...], *, simulator: str) -> None:
    """Fail closed: empty `save` must not dump all nodes by accident."""
    if save:
        return
    raise RuntimeError(
        f"{simulator}: ctx.sim(..., save=[...]) must list roles/nets to keep "
        "(selective by default); use save=['*'] or save=['allpub'] only for an explicit full dump"
    )


@dataclass(frozen=True)
class SimRequest:
    """Immutable description of one simulation to render and run."""

    analysis: str
    testbench: Path
    netlist: Path
    corner_file: Path | None
    params: dict[str, float]
    save: tuple[str, ...]
    resolved: dict[str, str]
    corner: str
    mc: int | None = None
    # MonteCarlo.variations when ``mc`` is set (mismatch|process|all).
    mc_variations: str | None = None
    analysis_template: Path | None = None
    temperature: float | None = None
    # MonteCarlo.seed when the user set one; None = simulator RNG default.
    mc_seed: int | None = None
    # Chunked MC window (Spectre numruns=mc_chunk_count firstrun=mc_chunk_start).
    mc_chunk_start: int | None = None
    mc_chunk_count: int = 1


@dataclass
class Rendered:
    """A rendered top-level deck ready for the simulator."""

    text: str
    filename: str
    seed_files: list[Path] = field(default_factory=list)
    search_paths: list[Path] = field(default_factory=list)
    extra_files: dict[str, str] = field(default_factory=dict)


class Simulator(Protocol):
    name: str
    version_tag: str

    def version(self) -> str: ...

    def check_supported(self, request: SimRequest) -> None: ...

    def render(self, request: SimRequest) -> Rendered: ...

    def run(self, rendered: Rendered, work_dir: Path) -> dict[str, Any]: ...

    def list_signals(self, raw_dir: Path) -> list[str]: ...

    def dataset(
        self, raw_dir: Path, save: tuple[str, ...], resolved: dict[str, str]
    ) -> dict[str, Wave]: ...
