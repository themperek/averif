"""Check selection via --only / --tags / --profile."""

from __future__ import annotations

from pathlib import Path

import pytest

from averif.errors import PlanError
from averif.filters import select_checks
from averif.measure import measure
from averif.spec import Spec, gt
from averif.testing import load_project_for_test


@measure(unit="dB")
def _gain(ctx):
    return 40.0


def _spec() -> Spec:
    spec = Spec("demo")
    spec.check(id="A", text="a", measure=_gain, limit=gt("1 dB"), tags=["smoke", "opt"])
    spec.check(id="B", text="b", measure=_gain, limit=gt("1 dB"), tags=["opt", "signoff"])
    spec.check(id="C", text="c", measure=_gain, limit=gt("1 dB"), tags=["signoff"])
    spec.check(id="D", text="d", measure=_gain, limit=gt("1 dB"))  # untagged
    return spec


def test_profile_smoke_selects_tagged():
    selected, filt = select_checks(_spec().checks, profile="smoke")
    assert [c.id for c in selected] == ["A"]
    assert filt["profile"] == "smoke"
    assert filt["resolved_tags"] == ["smoke"]


def test_profile_opt_includes_smoke_and_opt():
    selected, _ = select_checks(_spec().checks, profile="opt")
    assert [c.id for c in selected] == ["A", "B"]


def test_profile_signoff_includes_untagged():
    selected, filt = select_checks(_spec().checks, profile="signoff")
    assert [c.id for c in selected] == ["A", "B", "C", "D"]
    assert "resolved_tags" not in filt


def test_tags_and_only_compose():
    selected, filt = select_checks(_spec().checks, tags=["opt"], only=["A", "B", "C"])
    assert [c.id for c in selected] == ["A", "B"]
    assert filt["only"] == ["A", "B", "C"]
    assert filt["tags"] == ["opt"]


def test_unknown_profile():
    with pytest.raises(PlanError, match="unknown profile"):
        select_checks(_spec().checks, profile="turbo")


def test_empty_selection():
    with pytest.raises(PlanError, match="no checks selected"):
        select_checks(_spec().checks, tags=["missing"])


def test_ota_profile_smoke():
    project_dir = Path(__file__).resolve().parents[1] / "examples" / "ihp_ota_basic"
    plan = load_project_for_test(project_dir).plan("ota_5t", profile="smoke")
    assert set(plan.check_ids) == {"S1", "P1", "OP1"}
    assert plan.filter.get("profile") == "smoke"


def test_held_fixed_names_an_axis_this_plan_left_out():
    from types import SimpleNamespace

    from averif.planner import Condition, held_fixed_lines

    spec = Spec("demo")
    spec.check(id="T1", text="delay", measure=_gain, limit=gt("1 dB"), tags=["signoff"])
    spec.check(
        id="Topt",
        text="delay vs factor",
        measure=_gain,
        limit=gt("1 dB"),
        over={"factor": ["0.8", "1", "1.2", "1.5"]},
        tags=["opt"],
    )
    plan = SimpleNamespace(
        spec=spec,
        checks=[spec.checks[0]],
        conditions={"T1": []},
        effective_parameters={"factor": 1.0},
    )
    lines = held_fixed_lines(plan)
    assert len(lines) == 1
    assert "`factor` fixed at 1" in lines[0]
    assert "0.8, 1, 1.2, 1.5" in lines[0]
    assert "(tag opt)" in lines[0]

    sweeping = SimpleNamespace(
        spec=spec,
        checks=[spec.checks[0]],
        conditions={
            "T1": [
                Condition(
                    corner="ss",
                    mc=None,
                    params={"factor": 0.8},
                    args={},
                    axes={"factor": 0.8},
                ),
                Condition(
                    corner="ss",
                    mc=None,
                    params={"factor": 1.5},
                    args={},
                    axes={"factor": 1.5},
                ),
            ]
        },
        effective_parameters={"factor": 1.0},
    )
    assert held_fixed_lines(sweeping) == []
