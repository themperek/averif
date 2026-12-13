"""Check selection filters: --only, --tags, --profile (provenance, not policy)."""

from __future__ import annotations

from typing import Any

from averif.errors import PlanError
from averif.spec import Check

# Conventional profile → tag set. ``None`` means all checks (no tag filter).
# Users may ignore profiles entirely and use ``--only`` / no filter.
DEFAULT_PROFILES: dict[str, frozenset[str] | None] = {
    "smoke": frozenset({"smoke"}),
    "opt": frozenset({"smoke", "opt"}),
    "signoff": None,
}


def resolve_profile_tags(profile: str | None) -> frozenset[str] | None:
    """Return tags selected by ``profile``, or ``None`` for all checks."""
    if profile is None or profile == "":
        return None
    key = profile.strip()
    if key not in DEFAULT_PROFILES:
        known = ", ".join(sorted(DEFAULT_PROFILES))
        raise PlanError(f"unknown profile {profile!r} (known: {known})")
    return DEFAULT_PROFILES[key]


def select_checks(
    checks: list[Check],
    *,
    only: list[str] | None = None,
    tags: list[str] | None = None,
    profile: str | None = None,
) -> tuple[list[Check], dict[str, Any]]:
    """Filter checks; return ``(selected, filter_provenance)``.

    Composition: start from all checks, apply profile tag set (if any), then
    ``--tags`` (check must share at least one tag), then ``--only`` (IDs).
    Untagged checks appear only when there is no tag/profile tag filter
    (unfiltered run or ``--profile signoff``).
    """
    selected = list(checks)
    profile_tags = resolve_profile_tags(profile)
    tag_filter: set[str] | None = None
    if profile_tags is not None:
        tag_filter = set(profile_tags)
    if tags:
        requested = {item.strip() for item in tags if item.strip()}
        if not requested:
            requested_tags: set[str] | None = None
        else:
            requested_tags = requested
        if tag_filter is None:
            tag_filter = requested_tags
        elif requested_tags is not None:
            tag_filter = tag_filter & requested_tags

    if tag_filter is not None:
        selected = [check for check in selected if tag_filter.intersection(check.tags)]

    if only:
        known = {check.id for check in checks}
        missing = [item for item in only if item not in known]
        if missing:
            raise PlanError(f"unknown check id(s): {', '.join(missing)}")
        wanted = set(only)
        selected = [check for check in selected if check.id in wanted]

    if not selected:
        raise PlanError("no checks selected after --only/--tags/--profile filter")

    provenance: dict[str, Any] = {}
    if only:
        provenance["only"] = list(only)
    if tags:
        provenance["tags"] = [item.strip() for item in tags if item.strip()]
    if profile:
        provenance["profile"] = profile.strip()
    if tag_filter is not None:
        provenance["resolved_tags"] = sorted(tag_filter)
    return selected, provenance


def format_filter(filt: dict[str, Any] | None, *, empty: str = "") -> str:
    """Human-readable summary of a scorecard filter dict."""
    if not isinstance(filt, dict) or not filt:
        return empty
    from averif.units import format_compact

    parts: list[str] = []
    if filt.get("profile"):
        parts.append(f"profile={filt['profile']}")
    if filt.get("tags"):
        parts.append("tags=" + ",".join(str(tag) for tag in filt["tags"]))
    if filt.get("only"):
        parts.append("only=" + ",".join(str(item) for item in filt["only"]))
    if filt.get("vary"):
        parts.append("vary=" + ",".join(str(item) for item in filt["vary"]))
    if filt.get("set"):
        sets = filt["set"]
        if isinstance(sets, dict):
            formatted: list[str] = []
            for key, value in sorted(sets.items()):
                try:
                    text = format_compact(float(value))
                except (TypeError, ValueError):
                    text = str(value) if value is not None else "—"
                formatted.append(f"{key}={text}")
            parts.append("set=" + ",".join(formatted))
    if parts:
        return " ".join(parts)
    return empty if empty else str(filt)
