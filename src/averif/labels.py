"""Named invocation labels under `store/labels/` (latest / kept baselines)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from averif.errors import PlanError
from averif.store.hashing import atomic_write_text

_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
# Timestamped invocation names start with YYYYMMDD-HHMMSS_.
_INV_STAMP_RE = re.compile(r"^\d{8}-\d{6}_")
# System labels that should not become directory postfixes.
_EPHEMERAL_LABELS = frozenset({"latest", "current"})
# Separator so `20261114-…__ngspice_mc100` sorts by time, label at the end.
_KEEP_SEP = "__"


def labels_dir(store: Path) -> Path:
    return Path(store) / "labels"


def invocations_dir(store: Path) -> Path:
    return Path(store) / "invocations"


def validate_label(name: str) -> str:
    text = str(name).strip()
    if not text or not _LABEL_RE.match(text):
        raise PlanError(
            f"invalid label {name!r}: use a letter then letters/digits/_/./- "
            "(e.g. latest, v3, gain_ok)"
        )
    return text


def set_label(store: Path, name: str, invocation: str | Path, *, force: bool = False) -> Path:
    """Point `store/labels/<name>.json` at an invocation directory name.

    ``latest`` and ``current`` always move. Any other existing name stays put
    unless ``force`` is true or it already points at this invocation.
    """
    label = validate_label(name)
    inv_name = Path(invocation).name
    inv_path = invocations_dir(store) / inv_name
    if not inv_path.is_dir():
        raise PlanError(f"invocation not found: {inv_name}")
    directory = labels_dir(store)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{label}.json"
    if path.is_file() and label not in _EPHEMERAL_LABELS and not force:
        current = _label_invocation_name(path)
        if current and current != inv_name:
            raise PlanError(
                f"label {label!r} already points at {current}; pass --force to retarget"
            )
    atomic_write_text(
        path,
        json.dumps({"invocation": inv_name}, indent=2, sort_keys=True) + "\n",
    )
    return path


def describe_label(store: Path, invocation_name: str) -> str:
    """Filter and design hash recorded on that invocation's scorecard."""
    path = invocations_dir(store) / invocation_name
    score = path / "scorecard.yaml"
    if not score.is_file():
        return "filter=—\tdesign_hash=—"
    try:
        import yaml
    except ImportError:
        return "filter=—\tdesign_hash=—"
    try:
        loaded = yaml.safe_load(score.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return "filter=—\tdesign_hash=—"
    if not isinstance(loaded, dict):
        return "filter=—\tdesign_hash=—"
    design = loaded.get("design") or {}
    digest = str(design.get("design_hash") or "—")
    filt = (loaded.get("provenance") or {}).get("filter") or {}
    if not isinstance(filt, dict) or not filt:
        filter_text = "—"
    else:
        from averif.filters import format_filter

        filter_text = format_filter(filt, empty="—") or "—"
    return f"filter={filter_text}\tdesign_hash={digest}"


def _refuse_label_retarget(store: Path, label: str, invocation_name: str, *, force: bool) -> None:
    """Stop before a rename when a kept name already points somewhere else."""
    if force or label in _EPHEMERAL_LABELS:
        return
    path = labels_dir(store) / f"{label}.json"
    if not path.is_file():
        return
    current = _label_invocation_name(path)
    if current and current != invocation_name:
        raise PlanError(
            f"label {label!r} already points at {current}; pass --force to retarget"
        )


def _label_invocation_name(path: Path) -> str | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    inv = data.get("invocation")
    return str(inv) if inv else None


def get_label(store: Path, name: str) -> Path | None:
    """Return the invocation path for a label, or None if missing / invalid name."""
    text = str(name).strip()
    if not text or not _LABEL_RE.match(text):
        return None
    path = labels_dir(store) / f"{text}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    inv_name = data.get("invocation")
    if not inv_name:
        return None
    inv_path = invocations_dir(store) / str(inv_name)
    if not inv_path.is_dir():
        return None
    return inv_path.resolve()


def list_labels(store: Path) -> list[tuple[str, str]]:
    """Return `(label, invocation_name)` pairs sorted by label."""
    directory = labels_dir(store)
    if not directory.is_dir():
        return []
    rows: list[tuple[str, str]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        inv = data.get("invocation")
        if inv:
            rows.append((path.stem, str(inv)))
    return rows


def mark_latest(store: Path, invocation: str | Path) -> None:
    """Retarget `latest` and `current` after a successful run, and update `store/latest` symlink."""
    set_label(store, "latest", invocation)
    set_label(store, "current", invocation)
    _update_latest_symlink(store, Path(invocation).name)


def _update_latest_symlink(store: Path, inv_name: str) -> None:
    """Best-effort relative symlink ``store/latest -> invocations/<inv_name>``."""
    import os

    store = Path(store)
    link = store / "latest"
    target = Path("invocations") / inv_name
    tmp = store / f".latest.{os.getpid()}.tmp"
    try:
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        os.symlink(str(target), tmp)
        os.replace(tmp, link)
    except OSError:
        try:
            if tmp.is_symlink() or tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def keep_suffix(label: str) -> str:
    return f"{_KEEP_SEP}{validate_label(label)}"


def strip_keep_affix(invocation_name: str) -> str:
    """Drop a keep ``__<label>`` postfix from a timestamped invocation name."""
    if _KEEP_SEP not in invocation_name:
        return invocation_name
    left, right = invocation_name.rsplit(_KEEP_SEP, 1)
    if left and _INV_STAMP_RE.match(left) and _LABEL_RE.match(right):
        return left
    return invocation_name


def apply_run_labels(
    store: Path,
    directory: Path,
    *,
    as_label: str | None = None,
    force: bool = False,
) -> list[tuple[str, str]]:
    """Retarget ``latest``/``current`` and optional ``as_label`` after a run."""
    if not (Path(directory) / "scorecard.yaml").is_file():
        return []
    inv_name = Path(directory).name
    mark_latest(store, inv_name)
    applied: list[tuple[str, str]] = []
    if as_label:
        label = validate_label(as_label)
        set_label(store, label, inv_name, force=force)
        applied.append((label, inv_name))
    applied.append(("latest", inv_name))
    return applied


def rename_invocation_for_keep(
    store: Path, invocation: Path, label: str, *, force: bool = False
) -> Path:
    """Append ``__<label>`` to the invocation directory and retarget labels.

    Postfix keeps lexicographic order by run timestamp. Idempotent when the
    directory already ends with this label's suffix. Ephemeral labels
    (``latest`` / ``current``) are never used as directory affixes.
    """
    store = Path(store)
    label = validate_label(label)
    if label in _EPHEMERAL_LABELS:
        set_label(store, label, invocation)
        return Path(invocation).resolve()

    inv = Path(invocation).resolve()
    _refuse_label_retarget(store, label, inv.name, force=force)
    root = invocations_dir(store).resolve()
    if inv.parent != root:
        raise PlanError(f"invocation must live under {root}: {inv}")
    if not inv.is_dir():
        raise PlanError(f"invocation not found: {inv.name}")

    suffix = keep_suffix(label)
    if inv.name.endswith(suffix):
        set_label(store, label, inv)
        return inv

    # Drop a previous keep affix so re-keeping doesn't stack names.
    base = strip_keep_affix(inv.name)
    new_name = f"{base}{suffix}"
    dest = root / new_name
    if dest.exists():
        raise PlanError(f"cannot rename to {new_name}: already exists")

    inv.rename(dest)
    _retarget_labels(store, old_name=inv.name, new_name=new_name)
    set_label(store, label, dest, force=force)
    _rewrite_scorecard_invocation(dest, new_name)
    return dest.resolve()


def _retarget_labels(store: Path, *, old_name: str, new_name: str) -> None:
    directory = labels_dir(store)
    if not directory.is_dir():
        return
    for path in directory.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if data.get("invocation") == old_name:
            data["invocation"] = new_name
            atomic_write_text(path, json.dumps(data, indent=2, sort_keys=True) + "\n")
            if path.stem == "latest":
                _update_latest_symlink(store, new_name)


def _rewrite_scorecard_invocation(invocation: Path, new_name: str) -> None:
    """Best-effort: keep scorecard.yaml `invocation` field in sync with the dirname."""
    yaml_path = invocation / "scorecard.yaml"
    if not yaml_path.is_file():
        return
    try:
        import yaml
    except ImportError:
        return
    try:
        document = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return
    if not isinstance(document, dict):
        return
    document["invocation"] = new_name
    atomic_write_text(yaml_path, yaml.safe_dump(document, sort_keys=False))
