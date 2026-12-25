"""Pure native VACASK (.sim) verification spec — zero CADNIP, zero PDK."""

from __future__ import annotations

from averif import Spec, gt, in_range, lib

spec = Spec("vacask_native")

spec.check(
    id="BW1",
    text="RC low-pass -3 dB bandwidth around 1.59 kHz",
    measure=lib.bandwidth_3db,
    args={"out": "role:output", "f_ref": 10.0},
    limit=in_range("1.5 kHz", "1.7 kHz"),
    tags=["smoke"],
)

spec.check(
    id="PM1",
    text="Two-pole feedback loop phase margin > 45 deg (native VACASK acstb)",
    measure=lib.phase_margin,
    args={"probe": "role:loop"},
    limit=gt("45 deg"),
    tags=["smoke"],
)
