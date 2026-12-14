"""CMOS inverter spec: three timing checks on generic Level-1 models."""

from averif import Spec, lt

from measures import fall_time, propagation_delay, rise_time

spec = Spec("CMOS inverter")

T1 = spec.check(
    id="T1",
    text="Output rise time < 100 ps",
    measure=rise_time,
    limit=lt("100 ps"),
    corners=["tt", "ss", "ff"],
    tags=["smoke"],
)

T2 = spec.check(
    id="T2",
    text="Output fall time < 100 ps",
    measure=fall_time,
    limit=lt("100 ps"),
    corners=["tt", "ss", "ff"],
    tags=["smoke"],
)

T3 = spec.check(
    id="T3",
    text="Propagation delay (worst of rising/falling 50% edges) < 100 ps",
    measure=propagation_delay,
    limit=lt("100 ps"),
    corners=["tt", "ss", "ff"],
    tags=["smoke"],
)
