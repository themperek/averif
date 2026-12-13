# averif

**Analog verification built for human and human-supervised, AI-accelerated design.**

Requirements and measurements live in small, reviewable Python (`spec.py`,
`measures.py`), testbenches stay native SPICE or Spectre, and every run
produces an auditable deterministic scorecard (`PASS`, `FAIL`, or `NOT_EVALUATED`).

## Verification is software — for analog too

The motto behind [Cocotb](https://github.com/cocotb/cocotb) was
*verification is software*: digital verification took the best practices of
software — Python, `pytest`, continuous integration, code review in Git —
and verification became something you write, test, and review like any other
program.

For a long time, I have thought traditional analog and mixed-signal
verification tools are simply not up to the task — and that they should have
been built on software principles all along: text, Git, tests, review. AI
assistance makes this even more critical. 

`averif` applies that idea to analog. The requirement is a program
(`spec.py`), the proof procedure is a program (`measures.py`), the
testbench stays native SPICE/Spectre, and every run leaves evidence a
third person can audit. We optimize for:

- **Fast decisions.** `plan` catches bad parameters, units, and roles in
  seconds, before a license is burned. Content-hash caching and
  `check --from` (re-measure saved waveforms, zero simulations) keep the
  answer close to the edit.
- **Fat iterations.** Each `smoke → opt → signoff` iteration is rich, not
  just a screenshot: plan, events, timing, waveforms with marks on the
  measured features, and a scorecard with hashes and git provenance.
  Iteration is cheap, so do many of them — and keep the evidence.
- **Consistent, honest verdicts.** The same check keeps the same limit
  whatever profile selects it; runs are deterministic are  never a silent pass, 
  and no AI in exaction loop. An AI may draft a spec or propose a sizing change, but
  the simulator and the measure decide.
- **Easy to review — by humans and by LLMs.** Python is one of the easiest
  languages to read for both. A requirement is one `spec.check` call; a
  measure is one short, linear, top-to-bottom function with its equation in
  the docstring. That fits in a Git diff a designer can review in minutes,
  and in a context window an AI assistant can reason about — no GUI state,
  no screenshots, no limits buried in a spreadsheet.

If verification is software, it gets what software gets: tests, refactoring,
review, and CI.

### Why `averif`?

- **Auditable by humans and AI:** Specs and linear measurement functions live
  in typed Python with equations, waveform marks, and synthetic
  unit tests — easy for a designer to verify once and trust.
- **Deterministic oracle for sizing & architecture loops:** Once the spec is
  trusted, AI agents or optimization scripts can safely sweep parameters, test
  topology variants (`smoke` → `opt` → `compare` → `signoff`), and read
  `scorecard.yaml` under human supervision.
- **Native SPICE & Spectre, cached and honest:** Write portable `.cir` benches
  once for both `ngspice` and `spectre` (plus Spectre-native `.scs` such as
  `stb`/`iprobe` when needed). Content-hash caching reuses unchanged sims,
  `check --from` re-evaluates measures with zero sims, and missing or broken
  results are always `NOT_EVALUATED` - never a silent pass.

See [`docs/architecture.md`](docs/architecture.md) for the full design
principles and contracts, or jump straight into the self-contained
[`examples/ota_full_flow`](examples/ota_full_flow/README.md) tutorial and its
exported [sample scorecard](examples/ota_full_flow/reports/ngspice_signoff/scorecard.md).

A requirement is one `spec.check` call. This is the whole `spec.py` of the
hello-world project:

```python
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
```

`averif run` simulates it and writes a scorecard. The overview is a markdown table; this is the hello-world row:

**Scorecard: rc — PASS**

<table>
  <thead>
    <tr style="background-color:#f4f6f8">
      <th align="left">Status</th>
      <th align="left">ID</th>
      <th align="left">Requirement</th>
      <th align="left">Simulator</th>
      <th align="right">Worst</th>
      <th align="left">Limit</th>
    </tr>
  </thead>
  <tbody>
    <tr style="background-color:#e7f6ec">
      <td><strong>PASS</strong></td>
      <td><strong>B1</strong></td>
      <td>-3 dB bandwidth is 1 kHz +/- 10 %</td>
      <td><code>ngspice</code></td>
      <td align="right"><strong>1.00 kHz</strong></td>
      <td><code>in [900 Hz, 1.1 kHz]</code></td>
    </tr>
  </tbody>
</table>

## Install

From a checkout, with ngspice 42 or newer on `PATH`:

```bash
python -m pip install -e .
averif doctor
averif init hello
cd hello && averif run
```

`hello` is an RC low-pass. It uses ngspice's built-in resistor and capacitor.

`averif init amp --template ota` is a five-transistor OTA with level-1 MOS
cards in the netlist. It is a teaching circuit, not a foundry design.

### AI coding assistants (Agent Skill & live CLI reference)

`averif` ships a packaged Agent Skill (`SKILL.md` + auto-generated `references/`)
and live CLI introspection inside the Python package so LLMs can set up and
verify netlists even when `averif` is installed from PyPI:

```bash
averif guide                                   # bundled guide (topics: overview, cli, project, api, lib, all)
averif list lib                                # live signatures & docs of built-in averif.lib measures
averif skill install --target agents           # install into .agents/skills/averif (targets: agents, claude, codex, cursor; or --dest PATH)
```

## Next

| | |
| :--- | :--- |
| First hour tutorial (RC → 5T OTA → OP, stability, corners) | [`docs/getting_started.md`](docs/getting_started.md) |
| Day-to-day use | [`docs/user_guide.md`](docs/user_guide.md) |
| Typical design loop (smoke → sweep → signoff) | [`docs/typical_workflow.md`](docs/typical_workflow.md) |
| Writing a measure | [`docs/measures.md`](docs/measures.md) |
| Full-flow OTA tutorial (zero PDK, ngspice + Spectre) | [`examples/ota_full_flow/README.md`](examples/ota_full_flow/README.md) |
| Architecture, file schemas & contracts | [`docs/architecture.md`](docs/architecture.md) |
| AI Agent Skill (`SKILL.md`) | [`skills/averif/SKILL.md`](skills/averif/SKILL.md) |
| All examples (incl. IHP SG13G2) | [`examples/README.md`](examples/README.md) |

The IHP examples need compiled PSP OSDI models (`openvaf-r`) for ngspice.
[iic-osic-tools](https://github.com/iic-jku/iic-osic-tools) is a public image
that includes that compiler. `averif doctor` prints the compile commands.


`--sim fake` is an analytic stand-in for the bundled OTA and comparator only.
A fake scorecard says `PASS (fake engine, synthetic data)`. It is not a
circuit result. Other projects must use ngspice or Spectre.

## Run all tests

```bash
./venv/bin/python -m pip install -e ".[dev]"   # pytest + nox into ./venv
./venv/bin/python -m nox                        # everything except Spectre (ngspice default)
./venv/bin/python -m nox -s all                 # everything incl. Spectre (opt-in, needs a license)
```

## License

`averif` is licensed under the [Apache License, Version 2.0](LICENSE)
(`Copyright 2026 Tomasz Hemperek`, see the appendix in `LICENSE`).

Two bundled components keep their own licenses:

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

Python dependencies (declared in `pyproject.toml`) and the simulators
(ngspice, Spectre) are external and keep their own licenses.

