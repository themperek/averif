"""Full-flow verification spec for the self-contained Level-1 5T OTA.

Exercises every major averif feature across ngspice and Spectre:
- Profiles: smoke -> opt -> signoff
- Limits: gt, ge, lt, in_range, and informative=True
- Conditions: corners, over (Cartesian), points (co-varying), fixed, MonteCarlo
- Analyses: dcop, ac, noise, ac_psrr, ac_cm, tran, dc_xfer, stb (Spectre-native)
- Dependencies: ctx.need + requires=[...]
"""

from averif import MonteCarlo, Spec, ge, gt, in_range, lib, lt
from measures import (
    input_offset,
    open_loop_dc_gain,
    open_loop_output_noise,
    output_swing,
    step_delay_after_vos,
)

spec = Spec("Level-1 5T Differential OTA — Dual-Engine Full Flow")

P1 = spec.check(
    id="P1",
    text="Quiescent supply current within [25 uA, 60 uA] across corners",
    measure=lib.quiescent_current,
    args={"supply": "role:supply"},
    limit=in_range("25 uA", "60 uA"),
    corners=["tt", "ss", "ff"],
    tags=["smoke", "opt", "signoff"],
)

OP1 = spec.check(
    id="OP1",
    text="All MOS devices in saturation with Vds - Vdsat > 30 mV at nominal corner",
    measure=lib.min_saturation_margin,
    limit=gt("30 mV"),
    corners=["tt"],
    tags=["smoke", "opt", "signoff"],
)

G1 = spec.check(
    id="G1",
    text="Open-loop DC gain >= 35 dB across temperature and load",
    measure=open_loop_dc_gain,
    args={"out": "role:output", "in_p": "role:input_p", "in_n": "role:input_n"},
    limit=gt("35 dB"),
    over={"temperature": [-40, 27, 125], "cload": ["1p", "5p"]},
    corners=["tt"],
    tags=["smoke", "opt", "signoff"],
)

B1 = spec.check(
    id="B1",
    text="Gain-bandwidth product > 5 MHz across supply/temperature pairs",
    measure=lib.gain_bandwidth,
    args={"out": "role:output", "in_p": "role:input_p", "in_n": "role:input_n"},
    limit=gt("5 MHz"),
    points=[
        {"vdd": "1.6", "temperature": 125},
        {"vdd": "1.8", "temperature": 27},
        {"vdd": "2.0", "temperature": -40},
    ],
    corners=["tt"],
    tags=["opt", "signoff"],
)

N1 = spec.check(
    id="N1",
    text="Open-loop integrated output noise (10 Hz - 100 MHz) < 5 mVrms",
    measure=open_loop_output_noise,
    args={"spectrum": "onoise_spectrum", "analysis": "noise"},
    limit=lt("5 mV"),
    corners=["tt"],
    tags=["opt", "signoff"],
)

PS1 = spec.check(
    id="PS1",
    text="DC power-supply rejection ratio (PSRR) > 30 dB",
    measure=lib.psrr,
    args={"out": "role:output", "supply": "role:vdd_node"},
    limit=gt("30 dB"),
    corners=["tt"],
    tags=["opt", "signoff"],
)

CM1 = spec.check(
    id="CM1",
    text="DC common-mode rejection ratio (CMRR) > 45 dB",
    measure=lib.cmrr,
    args={"out": "role:output"},
    limit=gt("45 dB"),
    corners=["tt"],
    tags=["opt", "signoff"],
)

SR1 = spec.check(
    id="SR1",
    text="Unity-gain slew rate > 4 V/us across corners",
    measure=lib.slew_rate,
    args={"out": "role:output", "analysis": "tran"},
    limit=gt("4 V/us"),
    corners=["tt", "ss"],
    tags=["opt", "signoff"],
)

TS1 = spec.check(
    id="TS1",
    text="Unity-gain 1% settling time < 200 ns at 2 pF load",
    measure=lib.settling_time,
    args={"out": "role:output", "analysis": "tran", "tol": 0.01, "t_step": "50n"},
    limit=lt("200 ns"),
    fixed={"cload": "2p"},
    corners=["tt", "ss"],
    tags=["opt", "signoff"],
)

DC1 = spec.check(
    id="DC1",
    text="Open-loop DC output swing (informative)",
    measure=output_swing,
    informative=True,
    corners=["tt"],
    tags=["opt", "signoff"],
)

O1 = spec.check(
    id="O1",
    text="Input offset voltage spread < 20 mV (1 sigma, local mismatch MC)",
    measure=input_offset,
    limit=lt("20 mV"),
    mc=MonteCarlo(samples=50, stat="std", variations="mismatch"),
    corners=["mc"],
    tags=["signoff"],
)

D1 = spec.check(
    id="D1",
    text="Unity-gain 50% step delay (after Vos compensation) < 50 ns",
    measure=step_delay_after_vos,
    limit=lt("50 ns"),
    corners=["tt", "ss"],
    requires=[O1],
    tags=["signoff"],
)

PM1 = spec.check(
    id="PM1",
    text="Closed-loop unity-gain phase margin >= 60 deg (Spectre stb)",
    measure=lib.phase_margin,
    args={"probe": "role:feedback_probe"},
    limit=ge("60 deg"),
    corners=["tt", "ss", "ff"],
    tags=["signoff"],
)
