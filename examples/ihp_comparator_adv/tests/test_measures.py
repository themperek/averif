"""Fast synthetic unit tests for custom comparator measures (no simulator license needed)."""
import numpy as np
from averif.testing import SyntheticContext
from measures import input_offset, prop_delay


def test_prop_delay_synthetic_waveform():
    t = np.linspace(0, 1.5e-9, 1501)
    # Clock crosses 0.6 V at t = 0.500 ns
    clk = np.where(t < 0.49e-9, 0.0, np.minimum(1.2, (t - 0.49e-9) / 20e-12 * 1.2))
    # Differential output crosses +0.6 V at t = 0.575 ns -> expected delay = 75 ps
    vdiff = np.where(t < 0.565e-9, 0.0, np.minimum(1.2, (t - 0.565e-9) / 20e-12 * 1.2))

    ctx = SyntheticContext(
        params={"vdd": 1.2},
        needs={input_offset: 0.0012},
        waves={
            "role:clock": (t, clk),
            "role:input_p": (t, np.full_like(t, 0.61)),
            "role:input_n": (t, np.full_like(t, 0.59)),
            "role:output_p": (t, vdiff),
            "role:output_n": (t, np.zeros_like(t)),
        },
    )
    delay_s = prop_delay(ctx, overdrive=10e-3)
    assert abs(delay_s - 75e-12) < 0.5e-12
    assert len(ctx.last_run.marks) == 1
