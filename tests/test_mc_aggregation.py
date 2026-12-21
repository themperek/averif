"""Monte Carlo samples belong to one condition, never the whole sweep."""

import pytest

from averif import MonteCarlo, Spec, gt, in_range, lt, measure
from averif.checks import aggregate_checks, verdict_of


@measure(unit="V")
def offset(ctx):
    return 0.0


def checks(stat="std", limit=lt("4 mV"), **kwargs):
    spec = Spec("Offset")
    spec.check(id="BOTH", text="offset", measure=offset, limit=limit,
               mc=MonteCarlo(samples=3, stat=stat), **kwargs)
    return spec.checks


def samples(values, corner="mc", **axes):
    return [
        dict(check="BOTH", simulator="ngspice", status="ok", corner=corner,
             axes={**axes, "mc": i}, mc=i, value=value / 1000)
        for i, value in enumerate(values, 1)
    ]


def test_pooled_sigma_would_false_pass():
    low = samples([-1, 0, 1], spread=0.001)
    high = samples([-5, 0, 5], spread=0.005)
    spec = checks(over={"spread": [0.001, 0.005]})
    card, = aggregate_checks(spec, [row for pair in zip(low, high) for row in pair])
    fixed, = aggregate_checks(checks(fixed={"spread": 0.005}), high)
    assert card["status"] == verdict_of(spec, [card]) == "FAIL"
    assert card["value"] == pytest.approx(0.005)
    assert card["worst_condition"] == {"corner": "mc", "spread": 0.005}
    assert card["margin_pct"] == -25
    assert card["n_points"] == 6
    assert card["stats"] == fixed["stats"]
    assert card["stats"]["samples"] == 3


def test_different_corner_means_do_not_inflate_sigma():
    rows = samples([-1, 0, 1], "ss") + samples([98, 100, 102], "ff")
    card, = aggregate_checks(checks(corners=["ss", "ff"]), rows)
    assert card["status"] == "PASS"
    assert card["value"] == pytest.approx(0.002)
    assert card["worst_condition"] == {"corner": "ff"}


@pytest.mark.parametrize("limit", [gt("1 mV"), in_range("1 mV", "6 mV")])
def test_explicit_worst_cannot_hide_a_failing_group(limit):
    rows = samples([4, 5, 6], "ff") + samples([-1, 0, 1], "ss")
    card, = aggregate_checks(checks("mean", limit, worst="max"), rows)
    assert card["status"] == "FAIL"
    assert card["worst_condition"] == {"corner": "ss"}


@pytest.mark.parametrize("problem", ["missing", "duplicate", "invalid", "nonfinite"])
def test_incomplete_group_cannot_pass(problem):
    rows = samples([-1, 0, 1], "ss") + samples([-2, 0, 2], "ff")
    if problem == "missing":
        rows.pop()
    elif problem == "duplicate":
        rows[-1] = rows[-2]
    elif problem == "invalid":
        rows[-1].update(status="invalid", reason="bad sample")
    else:
        rows[-1]["value"] = float("nan")
    spec = checks()
    card, = aggregate_checks(spec, rows)
    assert card["status"] == "NOT_EVALUATED"
    assert card["reason"]
    assert verdict_of(spec, [card]) == "INCOMPLETE"
