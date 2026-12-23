"""One-line failure reasons for scorecards and ``averif why``."""

from __future__ import annotations

import re

_LIMIT = 160
_ERROR = re.compile(r"error|fatal|exception", re.IGNORECASE)
_DIAGNOSTIC = re.compile(r"\b(?:ERROR|FATAL)\s+\([A-Z][A-Z0-9_]*-\d+\)")
_BOILERPLATE = re.compile(
    r"^(?:error found by spectre\b|spectre:\s*because of the following error|spectre terminated prematurely\b)",
    re.IGNORECASE,
)
# Absolute paths inside a log line. Quotes and whitespace end the match.
_ABS = re.compile(r"/[^\s|'\"`<>]+")


def short_reason(text: str, *, limit: int = _LIMIT) -> str:
    """Collapse a log tail to one line and replace absolute paths with filenames.

    A single short sentence with no absolute path is returned unchanged, so an
    ``invalid(...)`` reason such as ``threshold_energy endpoints do not bracket
    a transition`` stays as the measure wrote it.
    """
    raw = (text or "").replace("\r\n", "\n").strip()
    if not raw:
        return ""
    if "\n" not in raw and " | " not in raw and len(raw) <= limit and not _ABS.search(raw):
        return raw
    if "\n" in raw:
        parts = [part.strip() for part in raw.splitlines()]
    else:
        parts = [part.strip() for part in raw.split(" | ")]
    parts = [part for part in parts if part]
    diagnostics = [part for part in parts if _DIAGNOSTIC.search(part)]
    preferred = [part for part in parts if _ERROR.search(part)]
    informative = [part for part in preferred if not _BOILERPLATE.search(part)]
    if diagnostics:
        chosen = diagnostics[0]
    elif informative:
        chosen = informative[0]
    elif preferred:
        chosen = preferred[0]
    else:
        chosen = parts[-1] if parts else raw
    chosen = _ABS.sub(lambda match: _basename(match.group(0)), chosen)
    return _cap(" ".join(chosen.split()), limit)


def simulator_failure(simulator: str, log: str, *, limit: int = _LIMIT) -> str:
    """``spectre: ERROR (SFE-23): ...`` from a simulator log."""
    detail = short_reason(log or "", limit=limit)
    if not detail:
        return f"{simulator} failed"
    if detail.lower().startswith(simulator.lower()):
        return _cap(detail, limit)
    prefix = f"{simulator}: "
    detail = short_reason(detail, limit=max(limit - len(prefix), 16))
    return _cap(prefix + detail, limit)


def _basename(path: str) -> str:
    trimmed = path.rstrip(".,:);]")
    name = trimmed.rsplit("/", 1)[-1]
    return name or trimmed


def _cap(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
    return text[: limit - 3].rstrip() + "..."
