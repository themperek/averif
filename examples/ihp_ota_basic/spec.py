from averif import Spec, gt, lib, lt

spec = Spec("IHP SG13G2 5T Differential OTA")

S1 = spec.check(
    id="S1",
    text="Open-loop DC gain >= 38 dB across temperature and load",
    measure=lib.dc_gain,
    args={"out": "role:output", "in_p": "role:input_p", "in_n": "role:input_n"},
    limit=gt("38 dB"),
    over={"temperature": [-40, 27, 125], "cload": ["1p", "5p"]},
    corners=["tt"],
    tags=["smoke", "opt", "signoff"],
)

S2 = spec.check(
    id="S2",
    text="Closed-loop phase margin >= 60 deg across PVT and load",
    measure=lib.phase_margin,
    args={"probe": "role:feedback_probe"},
    limit=gt("60 deg"),
    over={"temperature": [-40, 27, 125], "cload": ["1p", "5p"]},
    corners=["tt", "ss", "ff"],
    tags=["opt", "signoff"],
)

P1 = spec.check(
    id="P1",
    text="Quiescent supply current < 50 uA across temperature",
    measure=lib.quiescent_current,
    args={"supply": "role:supply"},
    limit=lt("50 uA"),
    over={"temperature": [-40, 27, 125]},
    corners=["tt"],
    tags=["smoke", "opt", "signoff"],
)

OP1 = spec.check(
    id="OP1",
    text="All MOS devices in saturation with Vds - Vdsat > 50 mV across temperature",
    measure=lib.min_saturation_margin,
    limit=gt("50 mV"),
    over={"temperature": [-40, 27, 125]},
    corners=["tt"],
    tags=["smoke", "opt", "signoff"],
)
