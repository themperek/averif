"""Optional schematic rendering for scorecards (RNL / rich-netlist)."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import warnings
from pathlib import Path
from typing import Any

_SUBCKT = re.compile(r"(?im)^\.subckt\s+([A-Za-z_][A-Za-z0-9_]*)")


def find_rnl() -> Path | None:
    """Locate the ``rnl`` CLI on PATH, then next to the active Python."""
    which = shutil.which("rnl")
    if which:
        return Path(which)
    sibling = Path(__import__("sys").executable).resolve().parent / "rnl"
    if sibling.is_file():
        return sibling
    return None


def render_rnl_schematic(
    netlist: Path,
    assets_dir: Path,
    *,
    rnl: Path | None = None,
    basename: str = "schematic",
) -> dict[str, Any] | None:
    """Render the top drawable RNL sheet to ``assets/<basename>.svg``."""
    sheets = render_rnl_schematics(netlist, assets_dir, rnl=rnl, basename=basename)
    return sheets[0] if sheets else None


def render_rnl_schematics(
    netlist: Path,
    assets_dir: Path,
    *,
    rnl: Path | None = None,
    basename: str = "schematic",
) -> list[dict[str, Any]]:
    """Render every drawable RNL sheet into ``assets/``.

    A single sheet is ``assets/<basename>.svg``. Several sheets are
    ``assets/<basename>_<cell>.svg``, top-level subcircuit first, then the
    others in ``.subckt`` order. Returns ``[]`` when the netlist has no
    drawable RNL, ``rnl`` is missing, or rendering fails (never raises).
    """
    netlist = Path(netlist)
    if not netlist.is_file():
        return []
    text = netlist.read_text(encoding="utf-8", errors="replace")
    if "@RNL" not in text:
        return []

    binary = Path(rnl) if rnl is not None else find_rnl()
    if binary is None:
        warnings.warn(
            f"rnl CLI not found; skipping schematic for {netlist}",
            UserWarning,
            stacklevel=2,
        )
        return []

    assets_dir = Path(assets_dir)
    assets_dir.mkdir(parents=True, exist_ok=True)

    try:
        with tempfile.TemporaryDirectory(prefix="averif-rnl-") as tmp:
            out = Path(tmp)
            proc = subprocess.run(
                [str(binary), "render", str(netlist), "-o", str(out)],
                check=False,
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()[:400]
                warnings.warn(
                    f"rnl render failed for {netlist}: {detail}",
                    UserWarning,
                    stacklevel=2,
                )
                return []
            chosen = _order_sheets(netlist, text, _drawable_svgs(out))
            if not chosen:
                warnings.warn(
                    f"rnl render produced no drawable SVG for {netlist}",
                    UserWarning,
                    stacklevel=2,
                )
                return []
            artifacts: list[dict[str, Any]] = []
            multiple = len(chosen) > 1
            for path in chosen:
                cell = _cell_name(netlist, path)
                filename = f"{basename}_{_safe_stem(cell)}.svg" if multiple else f"{basename}.svg"
                shutil.copy2(path, assets_dir / filename)
                caption = cell if multiple else f"Schematic ({netlist.name})"
                artifacts.append(
                    {
                        "kind": "schematic",
                        "source": "rnl",
                        "path": f"assets/{filename}",
                        "netlist": str(netlist.name),
                        "cell": cell,
                        "caption": caption,
                    }
                )
            return artifacts
    except OSError as exc:
        warnings.warn(
            f"rnl render error for {netlist}: {exc}",
            UserWarning,
            stacklevel=2,
        )
        return []


def _drawable_svgs(directory: Path) -> list[Path]:
    """Non-empty level SVGs from an ``rnl render`` directory."""
    found: list[Path] = []
    for path in sorted(directory.rglob("*.svg")):
        try:
            data = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "(nothing is drawn)" in data:
            continue
        if path.stat().st_size < 200:
            continue
        found.append(path)
    return found


def _order_sheets(netlist: Path, text: str, sheets: list[Path]) -> list[Path]:
    """Top-level subcircuits first, then the remaining cells in source order."""
    defined = _SUBCKT.findall(text)
    index = {name: pos for pos, name in enumerate(defined)}
    used = _instantiated_subckts(text, set(defined))

    def key(path: Path) -> tuple:
        cell = _cell_name(netlist, path)
        top = 0 if cell in index and cell not in used else 1
        return (top, index.get(cell, 10_000), cell)

    return sorted(sheets, key=key)


def _instantiated_subckts(text: str, names: set[str]) -> set[str]:
    used: set[str] = set()
    if not names:
        return used
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("*") or stripped.startswith("//"):
            continue
        if not stripped.lower().startswith("x"):
            continue
        for token in stripped.split():
            if token in names:
                used.add(token)
    return used


def _cell_name(netlist: Path, svg: Path) -> str:
    stem = netlist.stem
    name = svg.stem
    prefix = stem + "."
    if name.startswith(prefix):
        return name[len(prefix) :]
    return name


def _safe_stem(cell: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", cell).strip("._")
    return cleaned or "sheet"
