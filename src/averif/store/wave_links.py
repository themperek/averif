"""Named simulation work dirs under ``invocations/.../waves/<check>/<leaf>/``."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

_SAFE = re.compile(r"[^A-Za-z0-9._+-]+")
_SLUG = re.compile(r"[^a-z0-9]+")
_MAX_LEAF_LEN = 160


def slugify(text: str) -> str:
    """Lowercase ASCII slug suitable for asset and artifact filenames."""
    slug = _SLUG.sub("_", text.lower()).strip("_")
    return slug[:60] or "figure"


def slug_token(value: Any) -> str:
    """Filesystem-safe fragment for one slug component."""
    if isinstance(value, float):
        text = f"{value:.6g}"
    else:
        text = str(value)
    text = text.replace(" ", "")
    text = _SAFE.sub("_", text).strip("._")
    return text[:48] or "x"


def check_dir_name(check_id: str) -> str:
    """Top-level browse folder: check id, or ``_need`` when empty."""
    text = (check_id or "").strip()
    if not text:
        return "_need"
    return slug_token(text)


def wave_leaf(
    *,
    analysis: str,
    corner: str,
    mc: int | None,
    axes: dict[str, Any] | None = None,
    extras: dict[str, Any] | None = None,
    mc_chunk_start: int | None = None,
    mc_chunk_count: int = 1,
) -> str:
    """Leaf under ``waves/<check>/``: ``ss__overdrive_0.01__tran_strobe``."""
    parts = [slug_token(corner or "tt")]
    if mc is not None:
        if mc_chunk_start is not None and mc_chunk_count > 1:
            end = int(mc_chunk_start) + int(mc_chunk_count) - 1
            parts.append(f"mc{int(mc_chunk_start):03d}_{end:03d}")
        else:
            parts.append(f"mc{int(mc):03d}")
    for key, value in sorted((axes or {}).items()):
        if key == "mc":
            continue
        parts.append(f"{slug_token(key)}_{slug_token(value)}")
    for key, value in sorted((extras or {}).items()):
        if key in (axes or {}) or key == "mc":
            continue
        parts.append(f"{slug_token(key)}_{slug_token(value)}")
    parts.append(slug_token(analysis))
    leaf = "__".join(parts)
    if len(leaf) > _MAX_LEAF_LEN:
        digest = hashlib.sha256(leaf.encode("utf-8")).hexdigest()[:12]
        leaf = f"{leaf[:_MAX_LEAF_LEN - 14]}__{digest}"
    return leaf


def allocate_sim_dir(
    waves_dir: Path,
    *,
    sim_hash: str,
    check_id: str,
    leaf: str,
) -> Path:
    """Return ``waves/<check>/<leaf>/`` for this sim (create parents).

    On leaf collision with a different ``.sim_hash``, use ``<leaf>__<hash8>``.
    This directory is the only place netlist / log / ``raw/`` live for the run.
    """
    waves_dir = Path(waves_dir)
    check = check_dir_name(check_id)
    parent = waves_dir / check
    parent.mkdir(parents=True, exist_ok=True)

    dest = parent / leaf
    if _is_ours(dest, sim_hash):
        return dest
    if dest.exists() or dest.is_symlink():
        dest = parent / f"{leaf}__{sim_hash[:8]}"
        if _is_ours(dest, sim_hash):
            return dest
        if dest.is_symlink():
            dest.unlink()
        elif dest.is_file():
            dest.unlink()
        elif dest.is_dir() and not (dest / ".sim_hash").is_file():
            # Empty or foreign dir without marker — reuse after clear of marker mismatch handled above
            pass

    dest.mkdir(parents=True, exist_ok=True)
    try:
        (dest / ".sim_hash").write_text(sim_hash + "\n", encoding="utf-8")
    except OSError:
        pass
    return dest


def _is_ours(path: Path, sim_hash: str) -> bool:
    marker = path / ".sim_hash"
    if not path.is_dir() or path.is_symlink() or not marker.is_file():
        return False
    try:
        return marker.read_text(encoding="utf-8").strip() == sim_hash
    except OSError:
        return False
