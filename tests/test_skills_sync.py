"""Verify the packaged Agent Skill stays in sync with live CLI and Python APIs.

- `references/cli.md` and `references/api.md` are generated on demand by
  `averif guide` and `averif skill install` (never checked into git).
- Every `averif <cmd>` and `lib.<name>` referenced in prose (`SKILL.md`,
  `references/project_and_simulators.md`) must exist in live Python code.
- An installed skill directory must satisfy every relative link in `SKILL.md`.
"""

from __future__ import annotations

import re
from pathlib import Path

from averif import lib
from averif.cli import build_parser
from averif.guide import (
    builtin_measures,
    generate_api_reference,
    generate_cli_reference,
    install_skill,
    packaged_skill_path,
)


def test_generated_cli_and_api_references_cover_live_code():
    parser = build_parser()
    cli_md = generate_cli_reference()
    for cmd in parser._subparsers_map:  # noqa: SLF001
        assert f"### `averif {cmd}`" in cli_md

    api_md = generate_api_reference()
    for name, _unit, _args, _doc in builtin_measures():
        assert f"`lib.{name}`" in api_md


def test_skill_prose_only_references_real_commands_and_lib_measures():
    skill_root = packaged_skill_path()
    valid_cmds = set(build_parser()._subparsers_map)  # noqa: SLF001
    valid_lib = {name for name in dir(lib) if not name.startswith("_")}

    for md_path in [skill_root / "SKILL.md", skill_root / "references" / "project_and_simulators.md"]:
        text = md_path.read_text(encoding="utf-8")
        for cmd in re.findall(r"`averif\s+([a-z][a-z0-9_-]*)", text):
            assert cmd in valid_cmds, f"{md_path.name} references unknown CLI command `averif {cmd}`"
        for fn in re.findall(r"\blib\.([a-zA-Z_][a-zA-Z0-9_]*)", text):
            assert fn in valid_lib, f"{md_path.name} references unknown `lib.{fn}`"


def test_installed_skill_resolves_all_markdown_links(tmp_path: Path):
    dest = install_skill("agents", cwd=tmp_path)
    skill_md = (dest / "SKILL.md").read_text(encoding="utf-8")
    links = re.findall(r"\((references/[^)#]+)\)", skill_md)
    assert set(links) == {"references/cli.md", "references/api.md", "references/project_and_simulators.md"}
    for link in links:
        assert (dest / link).is_file(), f"installed skill is missing linked file {link}"
