"""Fast plan-time validation checks for ihp_ota_basic (no simulator required)."""
from pathlib import Path
from averif.testing import load_project_for_test


def test_ota_plan_expands_cleanly():
    project_dir = Path(__file__).resolve().parents[1]
    plan = load_project_for_test(project_dir).plan("ota_5t")
    assert set(plan.check_ids) == {"S1", "S2", "P1", "OP1"}
    # S2 uses tb/stb.scs -> automatically routed to spectre
    assert plan.simulator_for("S2") == "spectre"
    # S1 and P1 use tb/ac_op.cir -> project default remains ngspice (override with --sim spectre)
    assert plan.simulator_for("S1") == "ngspice"
    assert plan.design.netlist.is_file()
    assert "sg13_lv_nmos" in plan.design.netlist.read_text(encoding="utf-8")
