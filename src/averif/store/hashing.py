"""Recursive input SHA-256 hashing with (path, size, mtime) cache."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Iterable


def atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` via a sibling temp file and ``os.replace``."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)

_INCLUDE = re.compile(
    r"""(?ix)
    ^\s*
    (?:
        (?:ahdl_)?include\s+(?P<q1>["'])(?P<p1>[^"']+)(?P=q1)
      | load\s+(?P<q4>["'])(?P<p4>[^"']+)(?P=q4)
      | \.include\s+(?P<q2>["']?)(?P<p2>[^\s"']+)(?P=q2)
      | \.lib\s+(?P<q3>["']?)(?P<p3>[^\s"']+)(?P=q3)
    )
    """
)


class HashCache:
    """Persistent `(path, size, mtime) -> sha256` cache stored as `hashes.json`."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._data: dict[str, dict] = {}
        self._lock = threading.RLock()
        if self.path.is_file():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self._data = {}

    def save(self) -> None:
        with self._lock:
            atomic_write_text(self.path, json.dumps(self._data, indent=2, sort_keys=True) + "\n")

    def file_sha256(self, path: Path) -> str:
        path = Path(path).resolve()
        key = str(path)
        stat = path.stat()
        with self._lock:
            cached = self._data.get(key)
            if (
                cached
                and cached.get("size") == stat.st_size
                and cached.get("mtime_ns") == getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1e9))
                and cached.get("sha256")
            ):
                return str(cached["sha256"])
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self._data[key] = {
                "size": stat.st_size,
                "mtime_ns": getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1e9)),
                "sha256": digest,
            }
            return digest


def find_includes(text: str) -> list[str]:
    """Return include/lib/ahdl_include paths referenced in netlist text."""
    found: list[str] = []
    for line in text.splitlines():
        stripped = line.split("*", 1)[0].split("//", 1)[0]
        match = _INCLUDE.match(stripped)
        if not match:
            continue
        path = match.group("p1") or match.group("p2") or match.group("p3") or match.group("p4")
        if path:
            found.append(path)
    return found


def resolve_include(reference: str, base_dir: Path, search_paths: Iterable[Path] | None = None) -> Path | None:
    """Resolve an include path relative to `base_dir` then `search_paths`."""
    candidate = Path(reference)
    if candidate.is_absolute() and candidate.is_file():
        return candidate.resolve()
    direct = (base_dir / reference).resolve()
    if direct.is_file():
        return direct
    for root in search_paths or ():
        alt = (Path(root) / reference).resolve()
        if alt.is_file():
            return alt
    return None


def collect_input_files(
    deck_text: str,
    deck_dir: Path,
    *,
    seed_files: Iterable[Path] | None = None,
    search_paths: Iterable[Path] | None = None,
    extra_texts: Iterable[str] | None = None,
) -> list[Path]:
    """Recursively collect files referenced from a rendered deck and seeds."""
    seen: set[Path] = set()
    ordered: list[Path] = []
    queue: list[tuple[Path | None, str | None, Path | None]] = []

    for path in seed_files or ():
        resolved = Path(path).resolve()
        if resolved.is_file() and resolved not in seen:
            seen.add(resolved)
            ordered.append(resolved)
            queue.append((resolved, None, resolved.parent))

    resolved_deck_dir = Path(deck_dir).resolve()
    for ref in find_includes(deck_text):
        queue.append((None, ref, resolved_deck_dir))
    for extra in extra_texts or ():
        for ref in find_includes(extra):
            queue.append((None, ref, resolved_deck_dir))

    search = [Path(p).resolve() for p in (search_paths or [])]
    while queue:
        path, ref, base = queue.pop(0)
        if path is None:
            assert ref is not None and base is not None
            path = resolve_include(ref, base, search)
            if path is None or path in seen:
                continue
            seen.add(path)
            ordered.append(path)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for child in find_includes(text):
            queue.append((None, child, path.parent))
    return ordered


def simulation_hash(
    *,
    deck_text: str,
    input_hashes: dict[str, str],
    simulator: str,
    simulator_version: str,
    version_tag: str,
    extra_files: dict[str, str] | None = None,
) -> str:
    """SHA-256 over rendered deck, input file hashes, and simulator identity."""
    payload: dict[str, object] = {
        "deck": deck_text,
        "inputs": {key: input_hashes[key] for key in sorted(input_hashes)},
        "simulator": simulator,
        "simulator_version": simulator_version,
        "version_tag": version_tag,
    }
    if extra_files:
        payload["extra_files"] = {key: extra_files[key] for key in sorted(extra_files)}
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()
