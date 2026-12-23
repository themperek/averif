"""Bundled LLM/user guide, live CLI/API reference generator, and Agent Skill installer.

Python source (`cli.build_parser`, `averif.lib`, `averif.spec`, `averif.measure`,
`averif.oppoint`, `averif.testing`, `averif.api`) is the single source of truth for
`references/cli.md` and `references/api.md` — generated live on `averif guide` and
written into the installed skill directory on `averif skill install` (never checked
into git).
"""

from __future__ import annotations

import argparse
import inspect
import shutil
import sys
from pathlib import Path

from averif import api, lib, spec
from averif.errors import AverifError
from averif.measure import Context, Run, Wave, invalid, measure
from averif.oppoint import DeviceOp, OpPoint, oppoint_from_dict
from averif.testing import SyntheticContext

GUIDE_TOPICS = ("overview", "cli", "project", "api", "lib", "all")

SKILL_TARGETS: dict[str, str] = {
    "agents": ".agents/skills/averif",
    "claude": ".claude/skills/averif",
    "codex": ".codex/skills/averif",
    "cursor": ".cursor/skills/averif",
}

_GENERATED_HEADER = (
    "<!-- Generated from installed averif Python source by `averif skill install` / `averif guide`. -->\n"
)


def packaged_skill_path() -> Path:
    """Return the filesystem path of the bundled `averif` skill directory.

    Checks the wheel-installed location (`averif/skills/averif` next to this module)
    first, then the repository checkout (`<repo>/skills/averif`).
    """
    here = Path(__file__).resolve()
    candidates = (
        here.parent / "skills" / "averif",
        here.parents[2] / "skills" / "averif",
    )
    for candidate in candidates:
        if (candidate / "SKILL.md").is_file():
            return candidate
    searched = ", ".join(str(c) for c in candidates)
    raise AverifError(f"packaged averif skill not found (searched: {searched})")


def _first_doc_line(obj: object) -> str:
    doc = inspect.getdoc(obj) or ""
    for line in doc.splitlines():
        text = line.strip()
        if text:
            return text
    return ""


def _is_measure(obj: object) -> bool:
    return callable(obj) and hasattr(obj, "unit") and hasattr(obj, "_averif_figures")


def _measure_args_signature(fn: object) -> str:
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())
    if params and params[0].name == "ctx":
        params = params[1:]
    parts: list[str] = []
    for p in params:
        if p.default is inspect.Parameter.empty:
            parts.append(p.name)
        else:
            parts.append(f"{p.name}={p.default!r}")
    return ", ".join(parts)


def builtin_measures() -> list[tuple[str, str, str, str]]:
    """Return ``[(name, unit, args_str, summary)]`` for every `@measure` in `averif.lib`."""
    rows: list[tuple[str, str, str, str]] = []
    for name in sorted(dir(lib)):
        if name.startswith("_"):
            continue
        obj = getattr(lib, name)
        if _is_measure(obj):
            unit = str(getattr(obj, "unit", "") or "—")
            rows.append((name, unit, _measure_args_signature(obj), _first_doc_line(obj)))
    return rows


def format_lib_table() -> str:
    """Format built-in `averif.lib` measures as a clean aligned table for `averif list lib`."""
    rows = builtin_measures()
    if not rows:
        return "(no built-in measures)"
    w_name = max(len("measure"), *(len(r[0]) for r in rows))
    w_unit = max(len("unit"), *(len(r[1]) for r in rows))
    w_args = max(len("args"), *(len(r[2]) for r in rows))
    lines = [f"{'measure':<{w_name}}  {'unit':<{w_unit}}  {'args':<{w_args}}  summary"]
    for name, unit, args_str, summary in rows:
        lines.append(f"{name:<{w_name}}  {unit:<{w_unit}}  {args_str:<{w_args}}  {summary}")
    return "\n".join(lines)


# ------------------------------------------------------------------ Generated CLI reference


def _format_action_label(action: argparse.Action) -> str:
    if action.option_strings:
        flags = ", ".join(action.option_strings)
        if action.nargs == 0:
            return f"`{flags}`"
        meta = action.metavar or (action.dest.upper() if action.dest else "VAL")
        if action.nargs == "?":
            return f"`{flags} [{meta}]`"
        return f"`{flags} {meta}`"
    meta = action.metavar or action.dest
    if action.nargs == "?":
        return f"`[{meta}]`"
    if action.nargs == "+":
        return f"`{meta} [{meta} ...]`"
    return f"`{meta}`"


def _format_parser_section(heading: str, parser: argparse.ArgumentParser) -> list[str]:
    lines = [f"### `{heading}`", ""]
    desc = " ".join((parser.description or "").split())
    if desc:
        lines.append(desc)
        lines.append("")

    nested_subparsers: list[tuple[str, argparse.ArgumentParser]] = []
    arg_rows: list[tuple[str, str]] = []
    for action in parser._actions:  # noqa: SLF001
        if isinstance(action, argparse._HelpAction):  # noqa: SLF001
            continue
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            for sub_name, sub_parser in action.choices.items():
                nested_subparsers.append((f"{heading} {sub_name}", sub_parser))
            continue
        label = _format_action_label(action)
        help_text = " ".join((action.help or "").split())
        if action.choices:
            choices_str = ", ".join(str(c) for c in action.choices)
            if choices_str not in help_text:
                help_text = f"{help_text} (choices: `{choices_str}`)" if help_text else f"choices: `{choices_str}`"
        arg_rows.append((label, help_text))

    if arg_rows:
        lines.append("| Argument | Description |")
        lines.append("| :--- | :--- |")
        for label, help_text in arg_rows:
            lines.append(f"| {label} | {help_text} |")
        lines.append("")

    for sub_heading, sub_parser in nested_subparsers:
        lines.extend(_format_parser_section(sub_heading, sub_parser))
    return lines


def generate_cli_reference() -> str:
    """Generate `references/cli.md` directly from `averif.cli.build_parser()` and `averif.api`."""
    from averif.cli import build_parser

    parser = build_parser()
    lines = [_GENERATED_HEADER, "# averif CLI & Python API Reference", ""]
    lines.append("Exit codes: `0` PASS / INFO, `1` FAIL, `2` INCOMPLETE (`NOT_EVALUATED`), `3` config/CLI error.")
    lines.append("")
    lines.append("## CLI Commands")
    lines.append("")

    for name, sub_parser in parser._subparsers_map.items():  # noqa: SLF001
        lines.extend(_format_parser_section(f"averif {name}", sub_parser))

    lines.append("## Python API (`import averif`)")
    lines.append("")
    for fn_name in ("plan", "run", "simulate", "sweep"):
        fn = getattr(api, fn_name)
        sig = inspect.signature(fn)
        doc = _first_doc_line(fn)
        lines.append(f"- `averif.{fn_name}{sig}`" + (f" — {doc}" if doc else ""))
    lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------------------ Generated API & lib reference


def _public_methods(cls: type) -> list[str]:
    out: list[str] = []
    for name, member in sorted(cls.__dict__.items()):
        if name.startswith("_"):
            continue
        if isinstance(member, property):
            doc = _first_doc_line(member.fget)
            out.append(f".{name}" + (f" — {doc}" if doc else ""))
        elif callable(member):
            sig = str(inspect.signature(member)).replace("(self, ", "(").replace("(self)", "()")
            doc = _first_doc_line(member)
            out.append(f".{name}{sig}" + (f" — {doc}" if doc else ""))
    return out


def generate_api_reference() -> str:
    """Generate `references/api.md` directly from `averif.lib`, `spec`, `measure`, `oppoint`, and `testing`."""
    lines = [_GENERATED_HEADER, "# averif Python Specs, Measures & Built-in Library Reference", ""]

    lines.append("## Built-in `@measure` Functions (`from averif import lib`)")
    lines.append("")
    lines.append("| Measure | Unit | Arguments | Summary |")
    lines.append("| :--- | :--- | :--- | :--- |")
    for name, unit, args_str, summary in builtin_measures():
        args_disp = f"`{args_str}`" if args_str else "*(none)*"
        lines.append(f"| `lib.{name}` | `{unit}` | {args_disp} | {summary} |")

    helpers = [
        (name, getattr(lib, name))
        for name in sorted(dir(lib))
        if not name.startswith("_")
        and callable(getattr(lib, name))
        and getattr(getattr(lib, name), "__module__", "") == lib.__name__
        and not _is_measure(getattr(lib, name))
        and not isinstance(getattr(lib, name), type)
    ]
    if helpers:
        lines.extend(["", "## Built-in Helper Functions (`averif.lib`)", ""])
        for name, fn in helpers:
            sig = inspect.signature(fn)
            doc = _first_doc_line(fn)
            lines.append(f"- `lib.{name}{sig}`" + (f" — {doc}" if doc else ""))

    lines.extend(["", "## Spec, Limits, Monte Carlo & Decorators (`from averif import ...`)", ""])
    for name, obj in (
        ("Spec.check", spec.Spec.check),
        ("MonteCarlo", spec.MonteCarlo),
        ("gt", spec.gt),
        ("ge", spec.ge),
        ("lt", spec.lt),
        ("le", spec.le),
        ("in_range", spec.in_range),
        ("measure", measure),
        ("invalid", invalid),
        ("oppoint_from_dict", oppoint_from_dict),
        ("SyntheticContext", SyntheticContext),
    ):
        sig = str(inspect.signature(obj)).replace("(self, ", "(").replace("(self)", "()")
        doc = _first_doc_line(obj)
        lines.append(f"- `{name}{sig}`" + (f" — {doc}" if doc else ""))

    for title, cls in (
        ("Context", Context),
        ("Run", Run),
        ("Wave", Wave),
        ("OpPoint", OpPoint),
        ("DeviceOp", DeviceOp),
    ):
        lines.extend(["", f"## `{title}`", ""])
        for item in _public_methods(cls):
            lines.append(f"- `{item}`")

    lines.append("")
    return "\n".join(lines)


def generated_skill_files() -> dict[str, str]:
    """Return ``{relative_path_under_skill: markdown_text}`` for all auto-generated reference files."""
    return {
        "references/cli.md": generate_cli_reference(),
        "references/api.md": generate_api_reference(),
    }


def regenerate_skill_references(skill_dir: Path | None = None) -> list[Path]:
    """Write all auto-generated skill reference files from live Python source."""
    root = Path(skill_dir) if skill_dir is not None else packaged_skill_path()
    written: list[Path] = []
    for rel, content in generated_skill_files().items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        written.append(path)
    return written


# ------------------------------------------------------------------ Guide rendering & Skill install


def render_guide(topic: str = "overview") -> str:
    """Return the guide text for ``topic`` (CLI and API topics are generated live from code)."""
    if topic not in GUIDE_TOPICS:
        known = ", ".join(GUIDE_TOPICS)
        raise AverifError(f"unknown guide topic {topic!r}; choose one of: {known}")
    if topic == "cli":
        return generate_cli_reference()
    if topic in ("api", "lib"):
        return generate_api_reference()
    if topic == "all":
        parts = [render_guide(t) for t in ("overview", "cli", "project", "api")]
        return "\n---\n\n".join(part.strip() for part in parts) + "\n"
    rel = "SKILL.md" if topic == "overview" else "references/project_and_simulators.md"
    return (packaged_skill_path() / rel).read_text(encoding="utf-8")


def resolve_skill_dest(
    target: str | None = None,
    *,
    user: bool = False,
    dest: Path | None = None,
    cwd: Path | None = None,
) -> Path:
    """Compute the destination directory for installing the `averif` Agent Skill.

    Requires an explicit ``target`` or ``dest`` (no agent tool is assumed by default).
    """
    if dest is not None:
        return Path(dest).expanduser().resolve()
    if not target:
        known = ", ".join(SKILL_TARGETS)
        raise AverifError(
            f"choose where to install the skill with --target {{{known}}} or --dest PATH"
        )
    if target not in SKILL_TARGETS:
        known = ", ".join(SKILL_TARGETS)
        raise AverifError(f"unknown skill target {target!r}; choose one of: {known}")
    base = Path.home() if user else (Path(cwd) if cwd is not None else Path.cwd())
    return (base / SKILL_TARGETS[target]).resolve()


def install_skill(
    target: str | None = None,
    *,
    user: bool = False,
    dest: Path | None = None,
    cwd: Path | None = None,
    force: bool = False,
) -> Path:
    """Install the `averif` Agent Skill with freshly generated CLI/API references."""
    destination = resolve_skill_dest(target, user=user, dest=dest, cwd=cwd)
    if destination.exists() or destination.is_symlink():
        if not force:
            raise AverifError(
                f"{destination} already exists; pass --force to overwrite"
            )
        if destination.is_symlink() or destination.is_file():
            destination.unlink()
        else:
            shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        packaged_skill_path(),
        destination,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    # Refresh generated CLI/API references directly from the installed Python package.
    regenerate_skill_references(destination)
    return destination


if __name__ == "__main__":
    if "--regenerate" in sys.argv[1:]:
        for path in regenerate_skill_references():
            print(f"wrote {path}")
    else:
        print(render_guide(sys.argv[1] if len(sys.argv) > 1 else "overview"))
