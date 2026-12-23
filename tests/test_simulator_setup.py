"""Tests for [simulator].setup environment resolution across simulator adapters."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from averif.config import load_project_config
from averif.sim import create_adapter
from averif.sim.base import Rendered
from averif.sim.common import load_setup_env
from averif.sim.spectre import SpectreSimulator


def _make_executable(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_load_setup_env_from_script_and_inline(tmp_path: Path):
    script = tmp_path / "env.sh"
    script.write_text('export AVERIF_TEST_TOKEN="hello world"\n', encoding="utf-8")

    env = load_setup_env("env.sh", base_dir=tmp_path)
    assert env["AVERIF_TEST_TOKEN"] == "hello world"

    inline = load_setup_env("export AVERIF_INLINE_FLAG=42")
    assert inline["AVERIF_INLINE_FLAG"] == "42"


def test_load_setup_env_missing_script_raises(tmp_path: Path):
    with pytest.raises(RuntimeError, match="setup script not found"):
        load_setup_env("does_not_exist.sh", base_dir=tmp_path)


def test_spectre_adapter_uses_setup_script_for_path_and_env(tmp_path: Path):
    fake_bin = tmp_path / "bin"
    _make_executable(
        fake_bin / "fake_spectre",
        '#!/usr/bin/env bash\n'
        'if [ "$1" = "-W" ]; then\n'
        '  echo "sub-version 23.1.0.test (license=$AVERIF_FAKE_LIC)"\n'
        '  exit 0\n'
        'fi\n'
        'echo "LIC=$AVERIF_FAKE_LIC" >&2\n'
        'exit 1\n',
    )
    setup_sh = tmp_path / "scripts" / "sim_env.sh"
    setup_sh.parent.mkdir(parents=True)
    setup_sh.write_text(
        f'export PATH="{fake_bin}:$PATH"\n'
        'export AVERIF_FAKE_LIC="port@host"\n',
        encoding="utf-8",
    )
    (tmp_path / "project.toml").write_text(
        '[project]\nname = "setup_demo"\n'
        '[simulator]\ndefault = "spectre"\nsetup = "scripts/sim_env.sh"\n'
        '[simulator.spectre]\nbinary = "fake_spectre"\n',
        encoding="utf-8",
    )

    cfg = load_project_config(tmp_path)
    adapter = create_adapter("spectre", cfg)
    assert isinstance(adapter, SpectreSimulator)
    assert "23.1.0.test" in adapter.version()
    assert "port@host" in adapter.version()

    rendered = Rendered(text="// empty\n", filename="top.scs")
    outcome = adapter.run(rendered, tmp_path / "work")
    assert not outcome["ok"]
    assert "LIC=port@host" in outcome["log"]


def test_spectre_run_reports_missing_setup_script(tmp_path: Path):
    adapter = SpectreSimulator(binary="spectre", setup="missing_setup.sh", setup_dir=tmp_path)
    outcome = adapter.run(Rendered(text="// empty\n", filename="top.scs"), tmp_path / "work")
    assert not outcome["ok"]
    assert outcome["returncode"] == 127
    assert "setup script not found" in outcome["log"]
