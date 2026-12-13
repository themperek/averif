# Full-Flow 5T OTA Reference (ngspice & Spectre)

A self-contained, zero-PDK verification example (and end-to-end dual-engine
test) for [`averif`](../../README.md). It verifies a 6-transistor Level-1 5T
OTA on **both** `ngspice` and `spectre` — no foundry PDK, no OSDI build, and
no Verilog-A setup required (~5 s full signoff on stock `ngspice`).

> **See the output first:** Open the exported ngspice signoff scorecard at
> [`reports/ngspice_signoff/scorecard.md`](reports/ngspice_signoff/scorecard.md)
> (schematic, check table, Bode/noise/DC/MC/transient plots, and analytic tables).

![5T OTA schematic rendered from @RNL comments in dut/dut.cir](reports/ngspice_signoff/assets/schematic.svg)

## How it works

`averif` separates **what must pass** (Python), **how to measure it** (Python),
and **how to simulate it** (native SPICE/Spectre files + TOML wiring):

```text
spec.py  ──►  measures.py (+ averif.lib)  ──►  design.toml (roles, params, TBs)
                                                      │
scorecard.md + plots  ◄──  content-hashed cache  ◄──  ngspice / spectre
```

1. **Trace & plan:** `averif` dry-runs each check in [`spec.py`](spec.py) to
   discover every required analysis, corner, sweep point, and Monte Carlo sample
   before launching a simulator.
2. **Render & cache:** Each unique `(netlist, testbench, analysis, corner, params, mc)`
   is hashed into `store/runs/`. Unchanged sims are reused automatically across
   runs, `sweep`, and `check --from`.
3. **Measure & report:** Measures read waveforms by logical role (`role:output`,
   `role:supply`, …), compute scalar metrics, and render `scorecard.md`,
   `scorecard.yaml`, `devices.md`, custom `@figure` PNGs, and the optional
   `@RNL` schematic (if `rnl` is not installed, `averif` warns and skips the SVG).

## Where everything lives

| File / Folder | Role |
| :--- | :--- |
| [`spec.py`](spec.py) | **Requirements & test matrix** (`P1`…`PM1`): limits (`in_range`, `gt`, `ge`, `lt`, `informative`), `corners`, `over`, `points`, `fixed`, `MonteCarlo`, `requires`, and profiles (`smoke`, `opt`, `signoff`). |
| [`measures.py`](measures.py) | **Custom `@measure` functions, `@figure` plots, and `@analytic` tables** (`open_loop_dc_gain`, `open_loop_output_noise`, `output_swing`, `input_offset` via `ctx.bisect`, `step_delay_after_vos` via `ctx.need`). Other checks call `averif.lib` directly. |
| [`project.toml`](project.toml) | Simulator defaults/options (`ngspice` + `spectre`) and corner file maps (`tt`/`ss`/`ff`/`mc`). |
| [`designs/ota_5t/design.toml`](designs/ota_5t/design.toml) | Design wiring: DUT netlist, default parameters, signal `roles`, testbenches, and analyses. [`designs/ota_5t_wide/design.toml`](designs/ota_5t_wide/design.toml) inherits from it via `based_on = "ota_5t"` for `compare`. |
| [`dut/dut.cir`](dut/dut.cir), [`dut/dut_wide.cir`](dut/dut_wide.cir) | 5T OTA subcircuits with embedded `* @RNL` 0.4 schematic annotations. |
| [`models/`](models/) | Matched Level-1 MOS corner & mismatch cards for ngspice (`*.cir`) and Spectre (`*.scs`). |
| [`tb/`](tb/) & [`analyses/`](analyses/) | Portable SPICE benches (`.cir`: `dcop`, `ac`, `ac_psrr`, `ac_cm`, `noise`, `dc_xfer`, `tran`) + Spectre-native `tb/stb.scs` (`stb`/`iprobe`). |
| [`tests/test_ota_full_flow_measures.py`](tests/test_ota_full_flow_measures.py) | License-free unit tests for `measures.py` using `SyntheticContext`. |
| [`reports/ngspice_signoff/`](reports/ngspice_signoff/scorecard.md) | Published sample report (`averif publish ngspice_signoff`). |

### A quick taste of `spec.py` and `measures.py`

In [`spec.py`](spec.py), each requirement binds a measure, a limit, and conditions:

```python
P1 = spec.check(
    id="P1", text="Quiescent supply current within [25 uA, 60 uA]",
    measure=lib.quiescent_current, args={"supply": "role:supply"},
    limit=in_range("25 uA", "60 uA"), corners=["tt", "ss", "ff"],
    tags=["smoke", "opt", "signoff"],
)
D1 = spec.check(
    id="D1", text="Unity-gain 50% step delay (after Vos compensation) < 50 ns",
    measure=step_delay_after_vos, limit=lt("50 ns"),
    corners=["tt", "ss"], requires=[O1], tags=["signoff"],
)
```

In [`measures.py`](measures.py), measures are plain linear Python functions;
plots attach with `@<measure>.figure(...)` and read cached waveforms via `ctx.waves_for(row)`:

```python
@measure(unit="s")
def step_delay_after_vos(ctx: Context) -> float:
    vos = ctx.need(input_offset)  # reuses bisected DC offset per corner
    run = ctx.sim("tran", params={"vos": vos}, save=["role:input_p", "role:output"])
    inp, out = run.wave("role:input_p"), run.wave("role:output")
    ...
```

## Quick walkthrough

From this directory (`cd examples/ota_full_flow`):

```bash
# 1. Inspect & dry-run plan (no simulator launched)
averif list designs
averif list checks
averif plan ota_5t --profile smoke

# 2. Smoke check + ad-hoc operating point
averif run ota_5t --profile smoke --sim ngspice
averif keep --as smoke_ok
averif sim ota_5t --analysis dcop --corner ss --sim ngspice

# 3. Optimization subset + parameter sweep + variant comparison
averif run ota_5t --profile opt --sim ngspice --as ng_opt
averif sweep ota_5t --profile opt --vary ibias=10u:30u:3 --set cload=2p --sim ngspice
averif run ota_5t_wide --profile opt --sim ngspice --as ng_wide
averif compare ng_opt ng_wide

# 4. Full signoff (MC offset O1, ctx.need delay D1, Spectre stb PM1)
averif run ota_5t --profile signoff --sim ngspice --as ng_signoff
averif why PM1 ng_signoff           # explains why stb.scs is NOT_EVALUATED on ngspice

# 5. Re-evaluate from cache, rebuild report, publish, GC
averif check --from ng_opt
averif report ng_signoff
averif publish ng_signoff
averif cache gc --keep-days 30
```

### Running on Spectre

With `spectre` on `PATH`:

```bash
averif run ota_5t --profile opt --sim spectre --as sp_opt

averif run ota_5t --profile signoff --sim spectre --as sp_signoff
# PM1 (stb/iprobe) and O1 (MC) evaluate on this engine
```

## Automated tests

- Fast synthetic measure unit tests (no simulator): `pytest examples/ota_full_flow/tests/test_ota_full_flow_measures.py`
- Full-flow dual-engine integration suite: `pytest tests/test_full_flow.py`
- Full docs: [`docs/user_guide.md`](../../docs/user_guide.md) and [`docs/typical_workflow.md`](../../docs/typical_workflow.md)
