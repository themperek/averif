# averif

[![PyPI](https://img.shields.io/pypi/v/averif.svg)](https://pypi.org/project/averif/)


**Analog verification as code.**

`averif` is a Python framework for turning analog IC specifications into
executable tests using SPICE simulations. The specifications, measurement code
and testbenches can live in version control alongside the circuit design and be reviewed
and tested like any other software.

Install with `pip install averif`.

## Why?

I have been involved in [cocotb](https://github.com/cocotb/cocotb) since its
early days, when the motto was *verification is software*. For a long time I
wanted to try a similar approach for analog IC design.

If I write a function to measure the settling time, I want to have unit tests
for it. If I change the circuit, I want to run the same verification again and
see what improved and what got worse. I also want some consistency between projects.
Once a measurement function is written and tested, I want to reuse it.

For a larger ASIC, I would like to have the specifications, interfaces,
parameters and verification code of all blocks accessible as text, under
version control. It should be easy to understand the design from the top
level, review changes and go back in history.

Using Python also gives us access to existing software tools for unit testing,
CI and debugging, as well as libraries like NumPy, SciPy and SymPy for
numerical and symbolic calculations.

All this becomes even more useful with AI. An agent can navigate the design,
read the requirements and modify the circuit. The specification and measurement
code still need to be reviewed. The results come from SPICE and Python.

## Example: CMOS inverter

A CMOS inverter with a 20 fF load, a 1.8 V supply and generic MOS models
(no PDK needed). Let's check its rise time, fall time and propagation delay.

<img src="https://raw.githubusercontent.com/themperek/averif/main/examples/cmos_inverter/reports/ngspice_signoff/assets/schematic.svg" alt="CMOS inverter with load capacitor" width="260">

A requirement in [`spec.py`](https://github.com/themperek/averif/blob/main/examples/cmos_inverter/spec.py):

```python
from averif import Spec, lt
from measures import rise_time

spec = Spec("CMOS inverter")

T1 = spec.check(
    id="T1",
    text="Output rise time < 100 ps",
    measure=rise_time,
    limit=lt("100 ps"),
    corners=["tt", "ss", "ff"],
    tags=["smoke"],
)
```

The measurement in [`measures.py`](https://github.com/themperek/averif/blob/main/examples/cmos_inverter/measures.py)
(slightly shortened):

```python
from averif import Context, invalid, measure

@measure(unit="s")
def rise_time(ctx: Context) -> float:
    vdd = ctx.param("vdd")
    run = ctx.sim("tran", save=["role:input", "role:output"])
    out = run.wave("role:output")
    t10 = out.crossing(0.1 * vdd, edge="rising")
    t90 = out.crossing(0.9 * vdd, edge="rising", after=t10)
    if t10 is None or t90 is None:
        return invalid("Missing output transition")
    run.mark_span(t10, t90, label="Rise time", on="role:output")
    return t90 - t10
```

The [unit tests](https://github.com/themperek/averif/blob/main/examples/cmos_inverter/tests/test_cmos_inverter_measures.py) check the
measurements on synthetic waveforms, including a signal with no transition.
They run without a simulator.

Running `averif run` produces a [verification report](https://github.com/themperek/averif/blob/main/examples/cmos_inverter/reports/ngspice_signoff/scorecard.md).
Here are the worst results across the three corners:

| Check | Worst (ss) | Limit | Status |
| --- | ---: | ---: | --- |
| Rise time | 69.23 ps | < 100 ps | PASS |
| Fall time | 66.74 ps | < 100 ps | PASS |
| Propagation delay (worst edge) | 53.83 ps | < 100 ps | PASS |

<img src="https://raw.githubusercontent.com/themperek/averif/main/examples/cmos_inverter/reports/ngspice_signoff/assets/T1_output_rising_edge_zoomed_in_vs_out_across_corners_per_corne.png" alt="Output rise time across tt, ss and ff corners" width="650">

The plot is generated with a custom Python figure in the measurement file.
The schematic comes from [RNL (Rich Netlist)](https://github.com/rich-netlist/rnl)
annotations in the SPICE netlist.

The [full inverter example](https://github.com/themperek/averif/blob/main/examples/cmos_inverter/README.md) includes the
netlist, testbench and all three measurements.

## How it works

Requirements in `spec.py` select the measurements, limits and simulation
conditions (corners, parameter sweeps and Monte Carlo). Testbenches use native
SPICE syntax or simulator-specific syntax where needed. ngspice, VACASK, and
Spectre are supported.

The report includes specification margins and the worst-case conditions.
You can also reuse saved waveforms to evaluate modified measurements without
running the simulations again (`averif check --from`).

## Getting started

Install from [PyPI](https://pypi.org/project/averif/) using Python 3.11+
(preferably in a virtual environment). Install ngspice 42+, VACASK 0.4+, or
Spectre separately and make sure it is on your `PATH`.

```bash
python -m pip install averif
averif doctor
averif init hello
cd hello
averif run
```

This runs a simple RC filter verification without a repository checkout.
To run the inverter example, clone the repository:

```bash
git clone https://github.com/themperek/averif.git
cd averif/examples/cmos_inverter
averif run --sim ngspice
```

For development or to use the latest source instead of the PyPI release,
run `python -m pip install -e .` from the repository root.

For more involved circuits, see the [full OTA example](https://github.com/themperek/averif/blob/main/examples/ota_full_flow/README.md)
with corner sweeps and Monte Carlo, or the [other examples](https://github.com/themperek/averif/blob/main/examples/README.md),
including a StrongARM comparator and a pixel detector front-end using the
IHP SG13G2 open PDK.

There is also an [Agent Skill](https://github.com/themperek/averif/blob/main/skills/averif/SKILL.md) for AI coding
assistants. Install it with `averif skill install --target agents`.

- [Getting started guide](https://github.com/themperek/averif/blob/main/docs/getting_started.md)
- [User guide](https://github.com/themperek/averif/blob/main/docs/user_guide.md)
- [Design workflow](https://github.com/themperek/averif/blob/main/docs/typical_workflow.md)
- [Writing measurements](https://github.com/themperek/averif/blob/main/docs/measures.md)
- [Architecture](https://github.com/themperek/averif/blob/main/docs/architecture.md)

> This is still an early project. I would be interested in feedback from other analog and mixed-signal IC designers.

## License

`averif` is licensed under the [Apache License, Version 2.0](https://github.com/themperek/averif/blob/main/LICENSE)
(`Copyright 2026 Tomasz Hemperek`, see the appendix in `LICENSE`).

Bundled components keep their own licenses:

- the IHP SG13G2 Open-PDK subset in `examples/pdk/ihp_sg13g2/` is also
  Apache-2.0 (© IHP PDK Authors, upstream
  [IHP-Open-PDK](https://github.com/IHP-GmbH/IHP-Open-PDK));
- the PSP103/JUNCAP200 Verilog-A model in
  `examples/pdk/ihp_sg13g2/verilog-a/psp103/` is © NXP Semiconductors,
  CEA-Leti, and Delft University of Technology under the Si2 Compact
  Model Coalition In-Code Statement, **not** Apache-2.0; its notices must
  be retained;
- the OSDI build script `verilog-a/openvaf-compile-va.sh` is © 2023-2026
  the ngspice team under the BSD-3-Clause ("New BSD") license; its header
  is retained in the file.
