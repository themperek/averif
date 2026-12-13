"""Starter custom measures for the 5T OTA template.

All built-in checks in ``spec.py`` come from ``averif.lib``. Edit or copy the
example below whenever you need a project-specific metric, then import it in
``spec.py`` and unit-test it in ``tests/test_measures.py`` using
``SyntheticContext`` (no simulator required).
"""

from __future__ import annotations

from averif import Context, measure


@measure(unit="V")
def output_dc_voltage(ctx: Context, out: str = "role:output") -> float:
    """Quiescent DC output voltage $V_{\\mathrm{out,DC}}$ from the operating point."""
    run = ctx.sim("dcop", save=[out])
    vout = float(run.wave(out).value_at(t=0.0))
    run.mark_hline(vout, label=f"Vout = {vout:.3f} V", on=out)
    return vout
