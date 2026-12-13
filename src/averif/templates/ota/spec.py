from averif import Spec, gt, lib, lt

spec = Spec("Level-1 5T OTA")

S1 = spec.check(
    id="S1",
    text="Open-loop DC gain at 1 Hz",
    measure=lib.dc_gain,
    args={"out": "role:output", "in_p": "role:input_p", "in_n": "role:input_n"},
    limit=gt("40 dB"),
    tags=["smoke", "opt", "signoff"],
)

S2 = spec.check(
    id="S2",
    text="Open-loop unity-gain bandwidth (GBW)",
    measure=lib.gain_bandwidth,
    args={"out": "role:output", "in_p": "role:input_p", "in_n": "role:input_n"},
    limit=gt("5 MHz"),
    tags=["smoke", "opt", "signoff"],
)

PM1 = spec.check(
    id="PM1",
    text="Unity-gain phase margin (Tian loop gain)",
    measure=lib.tian_phase_margin,
    args={"voltage": "role:loop_v", "current": "role:loop_i"},
    limit=gt("60 deg"),
    tags=["opt", "signoff"],
)

OP1 = spec.check(
    id="OP1",
    text="Minimum MOSFET saturation headroom (Vds - Vdsat)",
    measure=lib.min_saturation_margin,
    limit=gt("50 mV"),
    tags=["smoke", "opt", "signoff"],
)

P1 = spec.check(
    id="P1",
    text="Quiescent supply current, bias branch plus tail",
    measure=lib.quiescent_current,
    args={"supply": "role:supply"},
    limit=lt("30 uA"),
    tags=["smoke", "opt", "signoff"],
)
