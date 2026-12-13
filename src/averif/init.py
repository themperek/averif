"""Copy a starter project into a new directory."""

from __future__ import annotations

import shutil
from importlib.resources import as_file, files
from pathlib import Path

from averif.errors import AverifError

TEMPLATES = ("rc", "ota")


def init_project(dest: Path, template: str = "rc") -> Path:
    """Create ``dest`` from a built-in template. The directory must not already exist."""
    if template not in TEMPLATES:
        known = ", ".join(TEMPLATES)
        raise AverifError(f"unknown template {template!r}; choose {known}")
    dest = Path(dest)
    if dest.exists():
        raise AverifError(f"{dest} already exists")
    source = files("averif.templates").joinpath(template)
    with as_file(source) as src_path:
        shutil.copytree(src_path, dest)
    project = dest / "project.toml"
    text = project.read_text(encoding="utf-8")
    project.write_text(text.replace('name = "TEMPLATE"', f'name = "{dest.name}"', 1), encoding="utf-8")
    design = dest / "design.toml"
    if design.is_file():
        dtext = design.read_text(encoding="utf-8")
        design.write_text(dtext.replace('name = "TEMPLATE"', f'name = "{dest.name}"', 1), encoding="utf-8")
    gitignore = dest / ".gitignore"
    if not gitignore.is_file():
        gitignore.write_text("store/\n__pycache__/\n*.pyc\n", encoding="utf-8")
    copied = dest / "__init__.py"
    if copied.is_file():
        copied.unlink()
    return dest
