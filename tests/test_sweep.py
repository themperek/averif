"""averif sweep parsing and fake-sim sensitivity table."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from averif.errors import PlanError
from averif.sweep import expand_vary_grid, parse_vary, run_sweep
from averif.testing import load_project_for_test


def test_parse_vary_linspace():
    name, values = parse_vary("ibias=10u:40u:4")
    assert name == "ibias"
    assert len(values) == 4
    assert values[0] == pytest.approx(10e-6)
    assert values[-1] == pytest.approx(40e-6)


def test_parse_vary_list():
    name, values = parse_vary("ibias=10u,20u,30u")
    assert name == "ibias"
    assert values == pytest.approx([10e-6, 20e-6, 30e-6])


def test_parse_vary_bad():
    with pytest.raises(PlanError):
        parse_vary("ibias")
    with pytest.raises(PlanError):
        parse_vary("ibias=1:2")


def test_ota_sweep_fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    project_dir = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    loaded = load_project_for_test(project_dir)
    # Keep sweep artifacts under a temp store so the example tree stays clean.
    monkeypatch.setattr(loaded.config, "store_path", tmp_path / "store")
    (tmp_path / "store").mkdir(parents=True)

    directory, code = run_sweep(
        loaded,
        "ota_5t",
        varies=["ibias=10u:30u:3"],
        profile="smoke",
        corner="tt",
        sim="fake",
    )
    assert directory.is_dir()
    assert (directory / "scorecard.yaml").is_file()
    assert (directory / "scorecard.md").is_file()
    document = yaml.safe_load((directory / "scorecard.yaml").read_text(encoding="utf-8"))
    assert document.get("sensitivity")
    assert len(document["sensitivity"]) == 3
    assert set(document["provenance"]["filter"]["resolved_tags"]) == {"smoke"}
    assert "ibias=10u:30u:3" in document["provenance"]["filter"]["vary"]
    md = (directory / "scorecard.md").read_text(encoding="utf-8")
    assert "## Sensitivity" in md
    assert "`ibias`" in md
    # Fake may PASS or FAIL; sweep should still complete with a known exit code.
    assert code in (0, 1, 2)


def test_expand_unknown_param():
    project_dir = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    design = load_project_for_test(project_dir).plan("ota_5t").design
    with pytest.raises(PlanError, match="unknown parameter"):
        expand_vary_grid(["nosuch=1:2:2"], design)
