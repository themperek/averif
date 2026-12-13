"""License-free unit tests for custom measures using SyntheticContext."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from averif.testing import SyntheticContext  # noqa: E402
from measures import output_dc_voltage  # noqa: E402


def test_output_dc_voltage():
    ctx = SyntheticContext(waves={"role:output": (np.array([0.0]), np.array([0.92]))})
    value = output_dc_voltage(ctx)
    assert abs(value - 0.92) < 1e-12
    assert ctx.last_run is not None
    assert len(ctx.last_run.marks) == 1
