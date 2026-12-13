from averif import MonteCarlo, Spec, lt
from measures import input_offset, overdrive_recovery, prop_delay

spec = Spec("IHP SG13G2 Dynamic Latched Comparator")

O1 = spec.check(
    id="O1",
    text="Input offset voltage spread < 5 mV (1 sigma)",
    measure=input_offset,
    limit=lt("5 mV"),
    # Offset histogram in the scorecard (each sample ≈ one bisection).
    mc=MonteCarlo(samples=50, chunk=25, stat="std", variations="mismatch"),
    corners=["mc"],
    tags=["opt", "signoff"],
)

C1 = spec.check(
    id="C1",
    text="Propagation delay < 350 ps across overdrive and PVT",
    measure=prop_delay,
    # Calibrated Open-PDK LV MOS (Xyce mos_tt/ss/ff) is slower than bare default-PSP.
    limit=lt("350 ps"),
    over={"overdrive": ["10m", "20m", "50m"]},
    corners=["tt", "ss", "ff"],
    # No requires=[O1]: C1 already bisects Vos via ctx.need; requiring O1 would
    # pull a full MC campaign into every C1 run.
    tags=["smoke", "opt", "signoff"],
)

R1 = spec.check(
    id="R1",
    text="Overdrive recovery time < 350 ps from 500 mV saturation",
    measure=overdrive_recovery,
    # Same calibrated-MOS budget as C1 (Xyce mos_tt/ss are slower than bare PSP).
    limit=lt("350 ps"),
    fixed={"sat_overdrive": "500m", "small_overdrive": "10m"},
    corners=["tt", "ss"],
    tags=["opt", "signoff"],
)
