# averif

**Analog verification as code.**

`averif` is a Python framework for turning analog IC specifications into
executable tests using SPICE simulations. The specifications, measurement code
and testbenches can live in version control alongside the circuit design and be reviewed
and tested like any other software.

## Why?

I have been involved in [cocotb](https://github.com/cocotb/cocotb) since its
early days, when the motto was *verification is software*. For a long time I
wanted to try a similar approach for analog IC design.

If I write a function to measure the settling time, I want to have unit tests
for it. If I change the circuit, I want to run the same verification again and
see what improved and what got worse.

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

## How it works

- Define requirements in `spec.py`, with limits, corners, parameter sweeps
  and Monte Carlo conditions.
- Use the built-in Python measurements or write your own in `measures.py`.
- Write testbenches in native simulator syntax (currently ngspice and
  Spectre are supported).
- Run the verification and get a report with measured values, margins,
  worst-case conditions and annotated waveforms.

You can reuse saved waveforms to evaluate modified measurements without
running the simulations again (`averif check --from`).

## Example: OTA

<img src="examples/ota_full_flow/reports/ngspice_signoff/assets/schematic.svg" alt="Five-transistor OTA schematic" width="300">

If you need a schematic, you can ask an AI agent to generate one from the
netlist. For example using [RNL (Rich Netlist)](https://github.com/rich-netlist/rnl).

A requirement from the [OTA example](examples/ota_full_flow/README.md):

```python
P1 = spec.check(
    id="P1",
    text="Quiescent supply current within [25 uA, 60 uA] across corners",
    measure=lib.quiescent_current,
    args={"supply": "role:supply"},
    limit=in_range("25 uA", "60 uA"),
    corners=["tt", "ss", "ff"],
    tags=["smoke", "opt", "signoff"],
)
```

A few results from the generated report:

| Check | Worst value | Limit | Status |
| --- | ---: | ---: | --- |
| Supply current | 39.42 uA | 25 to 60 uA | PASS |
| DC gain | 42.36 dB | > 35 dB | PASS |
| Settling time | 74.37 ns | < 200 ns | PASS |

<img src="examples/ota_full_flow/reports/ngspice_signoff/assets/TS1_waveform.png" alt="OTA worst-case settling time" width="400">

[Full verification report](examples/ota_full_flow/reports/ngspice_signoff/scorecard.md)
with schematic, plots, corner sweeps and Monte Carlo results. The example
uses simple MOS models and does not require a PDK. The report also shows a
phase margin check that could not be evaluated by the selected simulator.

## Getting started

With Python 3.11+ and ngspice 42+ on your `PATH`:

```bash
git clone https://github.com/themperek/averif.git
cd averif
python -m pip install -e .
averif doctor
averif init hello
cd hello
averif run
```

This runs a simple RC filter verification. For something more interesting,
see the [examples](examples/README.md), which include an OTA, a StrongARM
comparator and a pixel detector front-end using the IHP SG13G2 open PDK.

There is also an [Agent Skill](skills/averif/SKILL.md) for AI coding
assistants. Install it with `averif skill install --target agents`.

- [Getting started guide](docs/getting_started.md)
- [User guide](docs/user_guide.md)
- [Design workflow](docs/typical_workflow.md)
- [Writing measurements](docs/measures.md)
- [Architecture](docs/architecture.md)

> This is still an early project. I would be interested in feedback from other
analog and mixed-signal IC designers.

## License

`averif` is licensed under the [Apache License, Version 2.0](LICENSE)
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

