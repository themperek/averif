"""Identifier-only `{name}` substitution for SPICE and Spectre decks.

Native expressions such as `{vcm + vos/2}` are left untouched.
"""

from __future__ import annotations

import re

from averif.errors import PlanError

# `$` prefix is an RNL template (`${name}`), not an averif parameter.
_TOKEN = re.compile(r"(?<!\$)\{([a-zA-Z_][a-zA-Z0-9_.]*)\}")


def referenced_tokens(text: str) -> list[str]:
    """Return `{identifier}` tokens in source order, including duplicates."""
    return _TOKEN.findall(text)


def substitute(text: str, values: dict[str, str], *, source: str = "deck") -> str:
    """Replace clean `{identifier}` tokens. Unknown tokens are a plan error."""
    missing: list[str] = []

    def repl(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            missing.append(key)
            return match.group(0)
        return values[key]

    rendered = _TOKEN.sub(repl, text)
    if missing:
        names = ", ".join(sorted(set(missing)))
        raise PlanError(f"unresolved {{identifier}} in {source}: {names}")
    return rendered
