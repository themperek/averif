from averif import MonteCarlo, Spec, gt, lt
from measures import (
    LINEARITY_KEV,
    TOT_KEV,
    charge_gain,
    enc,
    gain_nonlinearity,
    hit,
    peaking_time,
    pulse_amplitude,
    quiescent_current,
    time_of_arrival,
    tot,
    tot_min_step,
    trim_coverage,
    trim_lsb,
    trimmed_threshold_error,
    untrimmed_threshold_error,
)

spec = Spec("IHP SG13G2 hybrid pixel front-end (Timepix3 style)")

BOTH = {"polarity": ["e", "h"]}
PVT = {"corners": ["tt", "ss", "ff"], "temperatures": [-20, 27, 60]}
MC = MonteCarlo(samples=50, chunk=25, stat="std", variations="mismatch")
MC_MIN = MonteCarlo(samples=50, chunk=25, stat="min", variations="mismatch")

# ---- smoke: operating point and a clean hit in both polarities
spec.check(
    id="P1",
    text="Pixel analog current < 8 uA (Timepix4 analog budget ~7.5 uA)",
    measure=quiescent_current,
    limit=lt("8 uA"),
    over=BOTH,
    tags=["smoke"],
)
spec.check(
    id="H1",
    text="10 keV deposit fires the pixel at a 3 keV threshold",
    measure=hit,
    limit=gt("0.5"),
    over=BOTH,
    fixed={"energy_keV": 10.0, "threshold_keV": 3.0},
    tags=["smoke"],
)

# ---- dynamic range, gain, linearity
spec.check(
    id="H2",
    text="2 keV deposit does not fire the pixel at a 3 keV threshold",
    measure=hit,
    limit=lt("0.5"),
    over=BOTH,
    fixed={"energy_keV": 2.0, "threshold_keV": 3.0},
    tags=["opt"],
)
spec.check(
    id="H3",
    text="40 keV deposit fires the pixel at a 30 keV threshold",
    measure=hit,
    limit=gt("0.5"),
    over=BOTH,
    fixed={"energy_keV": 40.0, "threshold_keV": 30.0},
    tags=["opt"],
)
spec.check(
    id="G1",
    text="Charge gain at 5 keV",
    measure=charge_gain,
    over=BOTH,
    informative=True,
    tags=["opt"],
)
spec.check(
    id="A1",
    text="CSA pulse amplitude up to 40 keV",
    measure=pulse_amplitude,
    over={"energy_keV": list(LINEARITY_KEV), **BOTH},
    informative=True,
    tags=["opt"],
)
spec.check(
    id="L1",
    text="Gain deviation from 5 keV gain within 10 % up to 40 keV",
    measure=gain_nonlinearity,
    limit=lt("0.1"),
    over=BOTH,
    tags=["opt"],
)
spec.check(
    id="K1",
    text="CSA peaking time at 10 keV",
    measure=peaking_time,
    over=BOTH,
    informative=True,
    tags=["opt"],
)

# ---- noise
spec.check(
    id="N1",
    text="ENC < 500 eV for detector capacitance up to 100 fF",
    measure=enc,
    limit=lt("500 eV"),
    over={"cdet": ["50f", "100f"], **BOTH},
    tags=["opt"],
)

# ---- time over threshold and time walk (3 keV threshold)
spec.check(
    id="T1",
    text="Time over threshold, 4 to 40 keV",
    measure=tot,
    over={"energy_keV": list(TOT_KEV), **BOTH},
    informative=True,
    tags=["opt"],
)
spec.check(
    id="T2",
    text="ToT increases monotonically from 4 to 40 keV",
    measure=tot_min_step,
    limit=gt("0 s"),
    over=BOTH,
    tags=["opt"],
)
spec.check(
    id="D1",
    text="Time of arrival (discriminator delay) versus energy",
    measure=time_of_arrival,
    over={"energy_keV": [4.0, 5.0, 10.0, 40.0], **BOTH},
    informative=True,
    tags=["opt"],
)

# ---- threshold equalization (global threshold + 5-bit per-pixel trim)
spec.check(
    id="S1",
    text="Trim DAC step in energy (nominal pixel)",
    measure=trim_lsb,
    over={"threshold_keV": [3.0, 30.0], **BOTH},
    informative=True,
    tags=["opt"],
)
EQUALIZATION = [(3.0, "e"), (3.0, "h"), (30.0, "e"), (30.0, "h")]
for index, (threshold_keV, polarity) in enumerate(EQUALIZATION, start=1):
    where = f"{threshold_keV:g} keV threshold, {'electrons' if polarity == 'e' else 'holes'}"
    point = {"threshold_keV": threshold_keV, "polarity": polarity}
    spec.check(
        id=f"U{index}",
        text=f"Untrimmed threshold dispersion (1 sigma), {where}",
        measure=untrimmed_threshold_error,
        fixed=point,
        mc=MC,
        corners=["mc"],
        informative=True,
        tags=["mc"],
    )
    spec.check(
        id=f"R{index}",
        text=f"Trimmed threshold dispersion < 300 eV (1 sigma), {where}",
        measure=trimmed_threshold_error,
        limit=lt("300 eV"),
        fixed=point,
        mc=MC,
        corners=["mc"],
        tags=["mc"],
    )
    spec.check(
        id=f"C{index}",
        text=f"Every pixel inside the trim range, {where}",
        measure=trim_coverage,
        limit=gt("0 eV"),
        fixed=point,
        mc=MC_MIN,
        corners=["mc"],
        tags=["mc"],
    )

# ---- signoff: process corners and -20..60 C
spec.check(
    id="P2",
    text="Pixel analog current < 8 uA over PVT",
    measure=quiescent_current,
    limit=lt("8 uA"),
    over={"temperature": PVT["temperatures"], **BOTH},
    corners=PVT["corners"],
    tags=["signoff"],
)
spec.check(
    id="N2",
    text="ENC < 500 eV at 50 fF over PVT",
    measure=enc,
    limit=lt("500 eV"),
    over={"temperature": PVT["temperatures"], **BOTH},
    corners=PVT["corners"],
    tags=["signoff"],
)
spec.check(
    id="H4",
    text="10 keV deposit fires at a recalibrated 3 keV threshold over PVT",
    measure=hit,
    limit=gt("0.5"),
    over={"temperature": PVT["temperatures"], **BOTH},
    fixed={"energy_keV": 10.0, "threshold_keV": 3.0},
    corners=PVT["corners"],
    tags=["signoff"],
)
spec.check(
    id="H5",
    text="2 keV deposit stays below a recalibrated 3 keV threshold over PVT",
    measure=hit,
    limit=lt("0.5"),
    over={"temperature": PVT["temperatures"], **BOTH},
    fixed={"energy_keV": 2.0, "threshold_keV": 3.0},
    corners=PVT["corners"],
    tags=["signoff"],
)
