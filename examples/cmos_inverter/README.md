# CMOS Inverter Demo (ngspice & Spectre)

The smallest useful `averif` project: one PMOS + one NMOS + load cap, three
timing checks, generic Level-1 models — no PDK and no OSDI build required.
This is the example to read first, and the one featured in the root README.

![CMOS inverter schematic with CL load, rendered from @RNL annotations in the netlist](reports/ngspice_signoff/assets/schematic.svg)

PMOS 12u/0.5u pulls up, NMOS 4u/0.5u pulls down (kp ratio 3:1, so the PMOS
is 3x wider for balanced edges), CL = 20 fF, VDD = 1.8 V.

## The whole verification is three checks

```python
T1 = spec.check(
    id="T1",
    text="Output rise time < 100 ps",
    measure=rise_time,
    limit=lt("100 ps"),
    corners=["tt", "ss", "ff"],
    tags=["smoke"],
)
```

and one linear measure investigates the waveform itself:

```python
@measure(unit="s")
def rise_time(ctx: Context) -> float:
    r"""Output rise time $t_r = t_{90\%} - t_{10\%}$ of the first rising output edge."""
    vdd = ctx.param("vdd")
    run = ctx.sim("tran", save=["role:input", "role:output"])
    out = run.wave("role:output")
    t10 = out.crossing(0.1 * vdd, edge="rising")
    t90 = out.crossing(0.9 * vdd, edge="rising", after=t10)
    if t10 is None or t90 is None:
        return invalid("output never rises through 10%..90% of VDD")
    run.mark_span(t10, t90, label=f"tr = {float(t90 - t10) * 1e12:.1f} ps", on="role:output")
    return t90 - t10
```

`fall_time` and `propagation_delay` (50%→50%, worst of the two edges) in
[`measures.py`](measures.py) follow the same pattern. Each of T1/T2 gets its
own zoomed single-edge `@figure` (IN/OUT across corners, per-corner
10%/90% vertical lines, rise/fall times in the legend) — rise:

![Output rising edge zoomed across corners](reports/ngspice_signoff/assets/T1_output_rising_edge_zoomed_in_vs_out_across_corners_per_corne.png)

and fall:

![Output falling edge zoomed across corners](reports/ngspice_signoff/assets/T2_output_falling_edge_zoomed_in_vs_out_across_corners_per_corn.png)

## Run it

From this directory:

```bash
averif run --sim ngspice        # T1/T2/T3 PASS, worst corner ss
averif run --sim spectre        # same decks on Spectre, if installed
```

Published ngspice report (RNL schematic, scorecard, plots):
[`reports/ngspice_signoff/scorecard.md`](reports/ngspice_signoff/scorecard.md)

| Check | Worst (ss) | Limit | Status |
| --- | ---: | ---: | --- |
| T1 rise time | 69.23 ps | < 100 ps | PASS |
| T2 fall time | 66.74 ps | < 100 ps | PASS |
| T3 propagation delay (worst edge) | 53.83 ps | < 100 ps | PASS |

License-free measure tests (including an RNL schematic test asserting the
CL capacitor is drawn): `pytest tests/test_cmos_inverter_measures.py` (in this directory,
or from the repo root:
`pytest examples/cmos_inverter/tests/test_cmos_inverter_measures.py`).

## Layout

| File | Role |
| :--- | :--- |
| [`spec.py`](spec.py) | T1–T3: measure + limit + corners |
| [`measures.py`](measures.py) | `rise_time` / `fall_time` / `propagation_delay` + separate T1/T2 zoomed figures |
| [`dut/dut.cir`](dut/dut.cir) | Inverter + CL subcircuit with `@RNL` schematic annotations |
| [`models/`](models/) | Generic Level-1 MOS tt/ss/ff cards (`.cir` + `.scs`); overlap caps reduced 10x vs the OTA cards so the 20 fF load is not dominated by feedthrough spikes |
| [`tb/tran.cir`](tb/tran.cir) | 100 ps input edges every 400 ps (no output ringing); passes `cload` into the DUT |
