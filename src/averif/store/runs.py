"""Simulation records, append-only hash→path index, and ``raw/`` GC."""

from __future__ import annotations

import json
import os
import shutil
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from averif.store.hashing import HashCache, atomic_write_text, collect_input_files, simulation_hash

_INDEX_NAME = "sim_index.jsonl"


def infer_store_root(invocation: Path, store_path: Path | None = None) -> Path | None:
    """Resolve the store directory for an invocation path."""
    if store_path is not None:
        return Path(store_path)
    resolved = Path(invocation).resolve()
    if resolved.parent.name == "invocations":
        return resolved.parent.parent
    candidate = resolved.parent.parent
    if (candidate / _INDEX_NAME).is_file():
        return candidate
    return None


@dataclass
class SimRecord:
    """One simulation directory under an invocation ``waves/`` tree."""

    sim_hash: str
    path: Path

    @property
    def raw_dir(self) -> Path:
        return self.path / "raw"

    @property
    def meta_path(self) -> Path:
        return self.path / "meta.json"

    @property
    def inputs_path(self) -> Path:
        return self.path / "inputs.json"

    @property
    def log_path(self) -> Path:
        return self.path / "sim.log"

    def has_raw(self) -> bool:
        try:
            return self.raw_dir.is_dir() and any(self.raw_dir.iterdir())
        except OSError:
            return False


class RunStore:
    """Hash→path index in ``store/sim_index.jsonl`` → real work dirs under ``waves/``.

    Waveform / netlist / log bytes live only in the invocation tree. The index
    is append-only, one ``{"hash": ..., "path": ...}`` object per line (later
    lines win), so concurrent invocations on one store never overwrite each
    other. A miss re-reads the file to pick up other processes' runs.
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        self.index_path = self.root / _INDEX_NAME
        self.hash_cache = HashCache(self.root / "hashes.json")
        self._index_lock = threading.Lock()
        self._index_cache: dict[str, str] | None = None
        self._index_offset = 0

    def record(self, sim_hash: str) -> SimRecord | None:
        rel = self._path_for_hash(sim_hash)
        if not rel:
            return None
        path = Path(rel)
        if not path.is_absolute():
            path = (self.root / rel).resolve()
        return SimRecord(sim_hash=sim_hash, path=path)

    def lookup(self, sim_hash: str) -> SimRecord | None:
        """The finished run for ``sim_hash``; running or failed runs are not hits."""
        record = self.record(sim_hash)
        if record is None or not record.meta_path.is_file():
            return None
        try:
            status = json.loads(record.meta_path.read_text(encoding="utf-8")).get("status", "ok")
        except (OSError, json.JSONDecodeError):
            return None
        if status != "ok":
            return None
        return record if record.has_raw() else None

    def _path_for_hash(self, sim_hash: str) -> str | None:
        rel = self._read_index().get(sim_hash)
        if rel is None:
            rel = self._read_index(refresh=True).get(sim_hash)
        if isinstance(rel, str) and rel.strip():
            return rel.strip()
        return None

    def _read_new_lines(self) -> dict[str, str]:
        """Entries appended since the last read; a partial last line waits for its newline."""
        if not self.index_path.is_file():
            return {}
        with self.index_path.open("rb") as handle:
            handle.seek(self._index_offset)
            chunk = handle.read()
        complete = chunk[: chunk.rfind(b"\n") + 1]
        self._index_offset += len(complete)
        mapping: dict[str, str] = {}
        for line in complete.decode("utf-8", errors="replace").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict) and item.get("hash") and item.get("path"):
                mapping[str(item["hash"])] = str(item["path"])
        return mapping

    def _read_index(self, refresh: bool = False) -> dict[str, str]:
        with self._index_lock:
            if self._index_cache is None:
                self._index_offset = 0
                self._index_cache = {}
                refresh = True
            if refresh:
                self._index_cache.update(self._read_new_lines())
            return dict(self._index_cache)

    def _write_location(self, sim_hash: str, work_dir: Path) -> None:
        work_dir = Path(work_dir).resolve()
        root = self.root.resolve()
        try:
            rel = str(work_dir.relative_to(root))
        except ValueError:
            rel = str(work_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"hash": sim_hash, "path": rel}, separators=(",", ":")) + "\n"
        self._read_index()
        with self._index_lock:
            assert self._index_cache is not None
            self._index_cache[sim_hash] = rel
            # One O_APPEND write per entry: atomic placement across processes.
            fd = os.open(self.index_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)

    def compute_hash(
        self,
        *,
        deck_text: str,
        deck_dir: Path,
        seed_files: list[Path],
        search_paths: list[Path],
        simulator: str,
        simulator_version: str,
        version_tag: str,
        extra_files: dict[str, str] | None = None,
    ) -> tuple[str, dict[str, str], list[Path]]:
        inputs = collect_input_files(
            deck_text,
            deck_dir,
            seed_files=seed_files,
            search_paths=search_paths,
            extra_texts=extra_files.values() if extra_files else None,
        )
        mapping: dict[str, str] = {}
        for path in inputs:
            try:
                rel = str(path.relative_to(self.root.parent))
            except ValueError:
                rel = str(path)
            mapping[rel] = self.hash_cache.file_sha256(path)
        digest = simulation_hash(
            deck_text=deck_text,
            input_hashes=mapping,
            simulator=simulator,
            simulator_version=simulator_version,
            version_tag=version_tag,
            extra_files=extra_files,
        )
        self.hash_cache.save()
        return digest, mapping, inputs

    def prepare(
        self,
        sim_hash: str,
        *,
        work_dir: Path,
        deck_name: str,
        deck_text: str,
        inputs: dict[str, str],
        meta: dict[str, Any],
        extra_files: dict[str, str] | None = None,
    ) -> SimRecord:
        """Write deck/meta into ``work_dir`` and register it in the sim index."""
        work_dir = Path(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        (work_dir / deck_name).write_text(deck_text, encoding="utf-8")
        for rel_name, content in (extra_files or {}).items():
            aux_path = work_dir / rel_name
            aux_path.parent.mkdir(parents=True, exist_ok=True)
            aux_path.write_text(content, encoding="utf-8")
        (work_dir / "inputs.json").write_text(
            json.dumps(inputs, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        payload = {
            **meta,
            "sim_hash": sim_hash,
            "created": meta.get("created") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        (work_dir / "meta.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (work_dir / "raw").mkdir(exist_ok=True)
        try:
            (work_dir / ".sim_hash").write_text(sim_hash + "\n", encoding="utf-8")
        except OSError:
            pass
        self._write_location(sim_hash, work_dir)
        return SimRecord(sim_hash=sim_hash, path=work_dir)

    def write_log(self, record: SimRecord, text: str) -> None:
        record.log_path.write_text(text, encoding="utf-8", errors="replace")

    def update_meta(self, record: SimRecord, **fields: Any) -> None:
        data: dict[str, Any] = {}
        if record.meta_path.is_file():
            data = json.loads(record.meta_path.read_text(encoding="utf-8"))
        data.update(fields)
        # Readers (lookup in other threads/processes) must never see a half-written file.
        atomic_write_text(record.meta_path, json.dumps(data, indent=2, sort_keys=True) + "\n")

    def known_hashes(self) -> set[str]:
        """Hashes listed in ``sim_index.jsonl``."""
        return set(self._read_index(refresh=True))

    def gc_raw(self, keep: set[str] | None = None) -> tuple[int, int]:
        """Delete unreferenced ``raw/`` dirs and every ``*.ahdlSimDB`` compile tree.

        Follows ``sim_index.jsonl`` into invocation ``waves/``. Returns
        ``(removed_raw_dirs, removed_ahdl_dirs)``.
        """
        keep = keep or set()
        removed_raw = 0
        removed_ahdl = 0
        for sim_hash in sorted(self.known_hashes()):
            record = self.record(sim_hash)
            if record is None:
                continue
            target = record.path
            if target.is_dir():
                removed_ahdl += drop_ahdl_simdb(target)
            if sim_hash in keep:
                continue
            raw = target / "raw"
            if raw.is_dir():
                shutil.rmtree(raw)
                removed_raw += 1
        return removed_raw, removed_ahdl

    def gc_raw_keep_days(self, keep_days: int = 30) -> tuple[int, int, int]:
        """Delete ``raw/`` for sims not referenced by recent invocations.

        Keeps hashes listed in ``results.parquet`` / ``events.jsonl`` of
        invocations modified within the last ``keep_days`` days. Also drops
        Spectre ``*.ahdlSimDB`` compile trees from every sim directory.
        Returns ``(removed_raw_dirs, kept_hashes, removed_ahdl_dirs)``.
        """
        keep_days = max(0, int(keep_days))
        keep = _recent_sim_hashes(self.root, keep_days=keep_days)
        removed_raw, removed_ahdl = self.gc_raw(keep=keep)
        return removed_raw, len(keep), removed_ahdl


def drop_ahdl_simdb(work_dir: Path) -> int:
    """Remove Spectre ``<deck>.ahdlSimDB`` directories (or symlinks) under ``work_dir``."""
    work_dir = Path(work_dir)
    if not work_dir.is_dir():
        return 0
    removed = 0
    for child in work_dir.iterdir():
        if child.name.endswith(".ahdlSimDB") and (child.is_dir() or child.is_symlink()):
            if child.is_symlink() or child.is_file():
                child.unlink()
            else:
                shutil.rmtree(child)
            removed += 1
    return removed


def ahdl_simdb_name(deck_filename: str) -> str:
    """Spectre writes ``<deck_stem>.ahdlSimDB`` next to the netlist."""
    return f"{Path(deck_filename).stem}.ahdlSimDB"


def _ahdl_has_objects(path: Path) -> bool:
    if not path.is_dir():
        return False
    return any(path.rglob("*.so"))


def seed_ahdl_from_cache(work_dir: Path, cache_dir: Path | None, deck_filename: str) -> bool:
    """Symlink a shared Spectre AHDL compile into ``work_dir`` if present.

    Recompiling ``PSP103VA`` costs ~10–15 s per job; content-addressed sim dirs
    would otherwise rebuild the same ``.so`` on every Vos / corner trial.
    """
    if cache_dir is None:
        return False
    work_dir = Path(work_dir)
    cache_dir = Path(cache_dir)
    name = ahdl_simdb_name(deck_filename)
    shared = cache_dir / name
    local = work_dir / name
    if local.exists() or local.is_symlink():
        return False
    if not _ahdl_has_objects(shared):
        return False
    local.symlink_to(shared.resolve())
    return True


def harvest_ahdl_to_cache(work_dir: Path, cache_dir: Path | None, deck_filename: str) -> bool:
    """Move a freshly compiled AHDL tree into the shared cache (flocked).

    Returns True when this call populated the cache. Parallel losers replace
    their local tree with a symlink to the winner's cache.
    """
    import fcntl

    if cache_dir is None:
        return False
    work_dir = Path(work_dir)
    cache_dir = Path(cache_dir)
    name = ahdl_simdb_name(deck_filename)
    local = work_dir / name
    shared = cache_dir / name
    if local.is_symlink() or not _ahdl_has_objects(local):
        return False

    cache_dir.mkdir(parents=True, exist_ok=True)
    lock_path = cache_dir / ".lock"
    populated = False
    with lock_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            if _ahdl_has_objects(shared):
                drop_ahdl_simdb(work_dir)
                local.symlink_to(shared.resolve())
            else:
                if shared.exists():
                    shutil.rmtree(shared)
                shutil.move(str(local), str(shared))
                local.symlink_to(shared.resolve())
                populated = True
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    return populated


def _recent_sim_hashes(store: Path, *, keep_days: int) -> set[str]:
    """Collect sim hashes from invocations newer than ``keep_days``."""
    from datetime import timedelta

    invocations = Path(store) / "invocations"
    if not invocations.is_dir():
        return set()
    cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)
    keep: set[str] = set()
    for inv in invocations.iterdir():
        if not inv.is_dir():
            continue
        try:
            mtime = datetime.fromtimestamp(inv.stat().st_mtime, tz=timezone.utc)
        except OSError:
            continue
        if mtime < cutoff:
            continue
        keep |= _hashes_from_invocation(inv)
    return keep


def _hashes_from_invocation(invocation: Path) -> set[str]:
    from averif.executor.events import iter_events
    from averif.store.table import unpack_sims

    found: set[str] = set()
    parquet = invocation / "results.parquet"
    if parquet.is_file():
        try:
            import pandas as pd

            frame = pd.read_parquet(parquet, columns=["sims"])
            for cell in frame["sims"].tolist():
                found.update(unpack_sims(cell))
        except Exception:
            pass
    for record in iter_events(invocation / "events.jsonl"):
        sim = record.get("sim")
        if sim and record.get("event") in {"finished", "cached", "started"}:
            found.add(str(sim))
    return found
