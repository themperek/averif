"""Spectre PSF readers: pip `psf-parser` (psfbin/psfascii) + ascii fallback."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from psf_parser import PsfFile
from psf_parser.binary.parser import PsfBinParser
from psf_parser.declaration import Datatype, TypeDeclaration

from averif.sim.psf.ascii_fallback import read_psfascii

__all__ = [
    "find_analysis_files",
    "read_psf",
    "read_psf_oppoint",
    "read_psfascii",
]


def read_psf(path: Path | str) -> dict[str, np.ndarray]:
    """Read a Spectre PSF file (binary or ascii) into named float arrays.

    Complex traces become magnitude arrays; phase is stored as
    ``<name>__phase_deg``. Sweep variables such as ``freq`` / ``time`` are
    included under their names. Falls back to the legacy ascii reader if
    ``psf-parser`` cannot parse the file.

    Spectre transient ``rawfmt=psfbin`` often writes *windowed* binary PSF
    without the ``Clarissa`` footer that stock ``psf-parser`` requires; those
    files are read via a lenient binary path.
    """
    path = Path(path)
    try:
        arrays = _arrays_from_registry(PsfFile(path))
        if arrays:
            return arrays
    except Exception:
        pass
    try:
        arrays = _read_psfbin_windowed(path)
        if arrays:
            return arrays
    except Exception:
        pass
    # Binary (or empty) parse failure → try lightweight ascii if the file is text.
    try:
        if _looks_like_psfascii(path):
            return read_psfascii(path)
    except Exception:
        pass
    raise ValueError(f"unable to parse Spectre PSF file: {path}")


class _LenientPsfBinParser(PsfBinParser):
    """Windowed Spectre psfbin pads the file; there is no Clarissa magic footer.

    Also fixes ``Datatype.INT8`` inside structs: binary PSF stores 1-byte
    fields right-aligned in a 4-byte big-endian word (e.g. ``00 00 00 02`` for
    ``region=2``), whereas upstream ``psf-parser`` reads the high byte (``0``)
    and skips the remaining 3 bytes.
    """

    def validate_signature(self) -> None:
        return

    def read_data(self, type_decl: TypeDeclaration) -> Any:
        if type_decl.datatype == Datatype.INT8:
            return self.reader.read_uint32() & 0xFF
        return super().read_data(type_decl)


def _looks_like_psfascii(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(6) == b"HEADER"


def _read_psfbin_windowed(path: Path) -> dict[str, np.ndarray]:
    parser = _LenientPsfBinParser(path)
    parser.parse()
    return _arrays_from_registry(parser.registry)


def _arrays_from_registry(psf: Any) -> dict[str, np.ndarray]:
    """Accept ``PsfFile`` or a ``Registry`` with sweeps/traces/values."""
    if hasattr(psf, "sweeps") and hasattr(psf, "traces") and hasattr(psf, "values"):
        decls = list(psf.sweeps) + list(psf.traces) + list(psf.values)
    else:
        return {}
    out: dict[str, np.ndarray] = {}
    for decl in decls:
        name = str(decl.name)
        series = _series_from_data(getattr(decl, "data", None))
        if series is None:
            continue
        if np.iscomplexobj(series):
            out[name] = np.asarray(np.abs(series), dtype=float)
            out[f"{name}__phase_deg"] = np.asarray(np.angle(series, deg=True), dtype=float)
        else:
            out[name] = np.asarray(series, dtype=float)
    return out


def _series_from_data(data: Any) -> np.ndarray | None:
    if data is None:
        return None
    if isinstance(data, Mapping):
        # Struct OP / info blobs are not waveform series.
        return None
    if isinstance(data, (int, float, complex, np.number)):
        return np.asarray([data])
    if isinstance(data, (str, bytes)):
        return None
    if isinstance(data, Sequence):
        if len(data) == 0:
            return np.asarray([], dtype=float)
        if isinstance(data[0], Mapping):
            return None
        return np.asarray(data)
    return np.asarray(data)


_MC_ITER_RE = None


def _mc_iteration_number(filename: str) -> int | None:
    """Extract 1-based Spectre MC iteration index from ``mcAverif-003_...``."""
    global _MC_ITER_RE
    if _MC_ITER_RE is None:
        import re

        _MC_ITER_RE = re.compile(r"(?:^|[^0-9])mcaverif-0*(\d+)_", re.IGNORECASE)
    match = _MC_ITER_RE.search(filename)
    return int(match.group(1)) if match else None


def find_analysis_files(raw_dir: Path, *, mc_index: int | None = None) -> dict[str, Path]:
    """Map analysis kinds to PSF files under a Spectre raw directory.

    When ``mc_index`` is given (e.g. for a chunked Spectre MC ``raw/`` containing
    ``mcAverif-001_...`` .. ``mcAverif-025_...``), prefer files matching that
    exact 1-based MC iteration index; if none carry an iteration prefix, fall
    back to non-indexed files.
    """
    raw_dir = Path(raw_dir)
    if not raw_dir.is_dir():
        return {}
    candidates = [
        path
        for path in sorted(raw_dir.rglob("*"))
        if path.is_file()
        and not path.name.lower().endswith((".montecarlo", ".mcdata"))
    ]
    if mc_index is not None:
        target = int(mc_index)
        matched = [p for p in candidates if _mc_iteration_number(p.name) == target]
        if matched:
            candidates = matched
        else:
            # If the raw dir contains indexed MC files for other runs, don't
            # silently return a different sample's waveforms.
            if any(_mc_iteration_number(p.name) is not None for p in candidates):
                return {}

    mapping: dict[str, Path] = {}
    for path in candidates:
        name = path.name.lower()
        if name.endswith(".ac") or name == "ac.ac":
            mapping["ac"] = path
        elif name.endswith(".info"):
            if "oppoint" not in mapping or "dcopinfo" in name:
                mapping["oppoint"] = path
        elif name.endswith(".dc"):
            # Prefer *dcOp*.dc (incl. mcAverif-001_dcOp.dc) over other .dc
            if "dc" not in mapping or "dcop" in name:
                mapping["dc"] = path
        elif name.endswith(".tran"):
            mapping["tran"] = path
        elif name.endswith(".noise"):
            mapping["noise"] = path
        elif name.endswith(".stb"):
            # Prefer loop-gain sweep (*.stb) over margin summary (*.margin.stb).
            if "margin" in name:
                mapping.setdefault("stb_margin", path)
            else:
                mapping["stb"] = path
    return mapping


def read_psf_oppoint(path: Path | str) -> dict[str, tuple[str, dict[str, float]]]:
    """Read Spectre ``dcOpInfo.info`` struct operating-point records.

    Returns ``{instance_name: (model_or_type, {param: float})}``.
    """
    path = Path(path)
    # Prefer _LenientPsfBinParser for binary PSF so INT8 struct fields (e.g.
    # region) are decoded from the low byte of the 4-byte big-endian word.
    loaders = (_parse_psfbin_registry, PsfFile) if not _looks_like_psfascii(path) else (PsfFile, _parse_psfbin_registry)
    for loader in loaders:
        try:
            psf = loader(path)
            records = _oppoint_from_registry(psf)
            if records:
                return records
        except Exception:
            continue
    try:
        if _looks_like_psfascii(path):
            return _parse_psfascii_oppoint(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        pass
    return {}


def _parse_psfbin_registry(path: Path) -> Any:
    parser = _LenientPsfBinParser(path)
    parser.parse()
    return parser.registry


def _oppoint_from_registry(psf: Any) -> dict[str, tuple[str, dict[str, float]]]:
    if not hasattr(psf, "values"):
        return {}
    out: dict[str, tuple[str, dict[str, float]]] = {}
    for decl in list(psf.values):
        data = getattr(decl, "data", None)
        if not isinstance(data, Mapping):
            continue
        name = str(decl.name)
        props = getattr(decl, "properties", None)
        prop_model = props.get("model", "") if isinstance(props, Mapping) else ""
        model = str(prop_model or getattr(decl, "type_name", "") or getattr(decl, "type", "") or "")
        params: dict[str, float] = {}
        for key, val in data.items():
            if isinstance(val, (int, float, np.number)) and not isinstance(val, bool):
                params[str(key).lower()] = float(val)
        if params:
            out[name] = (model, params)
    return out


def _parse_psfascii_oppoint(text: str) -> dict[str, tuple[str, dict[str, float]]]:
    """Lightweight parser for Spectre psfascii ``dcOpInfo.info`` VALUE blocks."""
    import re

    idx = text.find("\nVALUE")
    if idx < 0:
        idx = text.find("VALUE")
    if idx < 0:
        return {}
    body = text[idx:]
    end = body.find("\nEND")
    if end >= 0:
        body = body[:end]

    out: dict[str, tuple[str, dict[str, float]]] = {}
    # Match: "inst_name" "model_type" ( ... )
    block_re = re.compile(r'"([^"]+)"\s+"([^"]+)"\s*\(([^)]*)\)', re.DOTALL)
    pair_re = re.compile(r'"([^"]+)"\s+([-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)')
    for match in block_re.finditer(body):
        name, model, inner = match.group(1), match.group(2), match.group(3)
        params: dict[str, float] = {}
        for pmatch in pair_re.finditer(inner):
            try:
                params[pmatch.group(1).lower()] = float(pmatch.group(2))
            except ValueError:
                continue
        if params:
            out[name] = (model, params)
    return out
