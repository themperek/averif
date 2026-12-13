from averif import Spec, in_range, lib

spec = Spec("RC low-pass filter")

B1 = spec.check(
    id="B1",
    text="-3 dB bandwidth is 1 kHz +/- 10 %",
    measure=lib.bandwidth_3db,
    args={"out": "role:output"},
    limit=in_range("900 Hz", "1.1 kHz"),
    tags=["smoke"],
)
