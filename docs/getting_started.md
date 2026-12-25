# Getting started: your first hour with `averif`

This progressive tutorial takes you from an empty directory to verifying a
transistor-level amplifier with Bode plots, operating-point saturation checks,
portable phase margin, parameter sweeps, and corners — using free `ngspice`
alone (no commercial licenses or PDK build required).

## 0. Check your environment

```bash
averif doctor
```

You need `ngspice: OK` (version 42+) or `vacask: OK` (0.4+ with Cadnip for
`.cir` decks) and `matplotlib: OK`. Matplotlib is installed with averif
(`pip install averif`). Warnings about `spectre`, `vacask`, `rnl`, or `osdi`
are optional until you use those simulators, `@RNL` schematics, or the IHP
SG13G2 examples.

---

## 1. Hello world: RC low-pass filter

Scaffold the starter RC project and run it:

```bash
averif init hello
cd hello
averif run
```

You will see one line per requirement with its measured value, limit, and
margin:

```text
B1     PASS           1.00 kHz      in [900 Hz, 1.1 kHz]  (+49.5%)
verdict PASS  (.../store/invocations/..._hello_run)
label latest -> ..._hello_run
```

Inspect the full report and the auto-generated Bode plot:

```bash
averif show                          # prints store/latest/scorecard.md
# Bode plot with f-3dB mark: store/latest/assets/B1_waveform.png
```

### How the files fit together

Every `averif` project separates four concerns:

- `dut/dut.cir` — your circuit subcircuit (`rc_lowpass`), pure SPICE.
- `tb/ac.cir` + `analyses/ac.cir` — the testbench and `.ac` stimulus.
- `design.toml` — wires netlist, testbenches, analyses, logical signal `roles`
  (`output = "out"`), and default `parameters` (`r = "1k"`, `c = "159n"`).
- `spec.py` — your requirements (`spec.check(...)`), calling measures from
  `averif.lib` (or your own `measures.py`).

> **Note on `{param}` substitution:** `averif` replaces clean `{name}` tokens
> in `tb/*.cir` and `analyses/*.cir` using `design.toml [parameters]` (while
> leaving SPICE expressions like `{vcm + vos/2}` alone). Keep SPICE subcircuit
> defaults on `.subckt` headers and pass `{param}` from the testbench instance
> line (for example `Xdut in out rc_lowpass r={r} c={c}`).

---

## 2. Break the spec, diagnose it, and sweep `R`

Override `r` on the command line without editing any files:

```bash
averif run --set r=2k
averif why B1
```

`averif why B1` prints the failing value (`500.66 Hz`), the limit, the worst
condition (`r=2000`), and the exact path to `sim.log`.

To explore interactively and save a quick plot without touching `spec.py`:

```bash
averif sim --analysis ac --set r=2k --plot
```

Now sweep `r` across 5 values and inspect the sensitivity table:

```bash
averif sweep --vary r=500:2k:5
averif show
```

Finally, pin a baseline and compare two designs or parameter choices:

```bash
averif run --as baseline
averif run --set r=1.05k --as tweaked
averif compare baseline tweaked
```

---

## 3. Add a transient step check and a custom measure

Suppose you want to verify the 10%→90% rise time of the RC filter to a 1 V step.

1. Add a transient testbench `tb/tran.cir`:
   ```spice
   * 1 V step input into the RC low-pass filter
   Vin in 0 PULSE(0 1 10u 1n 1n 10m 20m)
   Xdut in out rc_lowpass r={r} c={c}
   ```
2. Add the analysis card `analyses/tran.cir`:
   ```spice
   .tran 2u 1.5m
   ```
3. Wire it in `design.toml`:
   ```toml
   [testbenches]
   tb_ac = "tb/ac.cir"
   tb_tran = "tb/tran.cir"

   [analyses]
   ac = "tb_ac"
   tran = "tb_tran"
   ```
4. Write a linear `@measure` function in `measures.py`:
   ```python
   from averif import Context, invalid, measure

   @measure(unit="s")
   def rise_time_10_90(ctx: Context, out: str = "role:output") -> float:
       r"""10% to 90% step rise time $t_r = t_{90\%} - t_{10\%}$."""
       run = ctx.sim("tran", save=[out])
       wave = run.wave(out)
       t10 = wave.crossing(0.1, edge="rising")
       t90 = wave.crossing(0.9, edge="rising", after=t10)
       if t10 is None or t90 is None:
           return invalid("step never crossed 10% and 90%")
       run.mark_span(t10, t90, label=f"tr = {(t90 - t10)*1e6:.1f} us", on=out)
       return t90 - t10
   ```
5. Unit-test it **without a simulator** in `tests/test_measures.py`:
   ```python
   import math
   import numpy as np
   from averif.testing import SyntheticContext
   from measures import rise_time_10_90

   def test_rise_time_matches_rc():
       tau = 159e-6
       t = np.linspace(0.0, 1.5e-3, 1500)
       v = 1.0 - np.exp(-t / tau)
       ctx = SyntheticContext(waves={"role:output": (t, v)})
       tr = rise_time_10_90(ctx)
       expected = tau * math.log(9.0)  # ln(0.9/0.1) * RC ≈ 2.2 * RC
       assert abs(tr - expected) / expected < 0.01
   ```
6. Add the check to `spec.py`:
   ```python
   from averif import in_range
   from measures import rise_time_10_90

   T1 = spec.check(
       id="T1",
       text="10%-90% step rise time is ~350 us (+/- 15%)",
       measure=rise_time_10_90,
       limit=in_range("300 us", "400 us"),
       tags=["smoke"],
   )
   ```

Run `pytest tests/` to verify the measure math, then `averif run` to simulate
and generate `store/latest/assets/T1_waveform.png` with the rise-time span
shaded directly on the step response.

---

## 4. Your first transistor circuit: Level-1 5T OTA

Now create the built-in 5-transistor operational transconductance amplifier
(OTA) starter project:

```bash
cd ..
averif init amp --template ota
cd amp
averif run
averif show
```

Out of the box, `amp` verifies five fundamental analog IC specs on stock
`ngspice`:

| Check | Requirement | Measure |
| :--- | :--- | :--- |
| `S1` | Open-loop DC gain > 40 dB | `lib.dc_gain` |
| `S2` | Unity-gain bandwidth (GBW) > 5 MHz | `lib.gain_bandwidth` |
| `PM1` | Unity-gain phase margin > 60 deg | `lib.tian_phase_margin` |
| `OP1` | Minimum MOSFET saturation margin (`Vds - Vdsat`) > 50 mV | `lib.min_saturation_margin` |
| `P1` | Quiescent supply current < 30 uA | `lib.quiescent_current` |

Check the plots written to `store/latest/assets/`:
- `S1_waveform.png` / `S2_waveform.png` — open-loop Bode magnitude & phase with
  DC gain and unity-gain crossing marked.
- `PM1_tian_bode.png` — closed-loop Tian return-ratio Bode plot with UGF and
  phase margin marked (portable across both `ngspice` and `spectre`).
- `schematic.svg` — rendered automatically from `* @RNL` comments in
  `dut/dut.cir` if `rnl` is installed.

### Inspect every transistor's DC operating point

The fastest way to debug bias points and saturation headroom is:

```bash
averif sim --analysis dcop --devices
```

This prints node voltages, supply current, and a full transistor table:

```text
device   type        Id        Vgs        Vth        Vov        Vds      Vdsat  Vds-Vdsat        gm         ro  gm/Id  region
xdut.m1  nmos   4.93 uA  590.95 mV  450.00 mV  140.95 mV  868.02 mV  140.94 mV  727.08 mV  70.00 uS  5.24 MOhm   14.2  SAT
...
xdut.m5  nmos   9.87 uA  651.51 mV  450.00 mV  201.51 mV  309.06 mV  201.51 mV  107.54 mV  97.92 uS  2.57 MOhm    9.9  SAT
```

You can also access this exact table inside any custom `@measure` via
`op = run.oppoint()` — for example `op["M1"].gm_id`, `op["M5"].vds_margin`, or
`op.mos()`.

### Explore bias trade-offs with `sweep`

See how increasing `ibias` trades quiescent current (`P1`) against gain (`S1`),
GBW (`S2`), and tail saturation margin (`OP1`):

```bash
averif sweep --profile opt --vary ibias=5u:25u:5
averif show
```

---

## 5. Adding PVT corners (`tt` / `ss` / `ff`)

Starter projects omit `[corners]` in `project.toml` and run one `nominal`
condition. To verify across process, voltage, and temperature:

1. Move the `.model` cards out of `dut/dut.cir` into `models/tt.cir`,
   `models/ss.cir` (higher `vto`, lower `kp`), and `models/ff.cir` (lower `vto`,
   higher `kp`).
2. Register the corner files in `project.toml`:
   ```toml
   [corners]
   default = ["tt"]
   files = { tt = "models/tt.cir", ss = "models/ss.cir", ff = "models/ff.cir" }
   ```
3. Add `corners=["tt", "ss", "ff"]` and `over={"temperature": ["-40", "27", "125"]}`
   to checks in `spec.py`.

See [`examples/ota_full_flow`](../examples/ota_full_flow/README.md) for a
complete zero-PDK project with corners, local-mismatch Monte Carlo, PSRR, CMRR,
noise, transient settling, and two topology variants (`ota_5t` vs `ota_5t_wide`).

---

## 6. Importing schematics and moving to a foundry PDK

`averif` is intentionally netlist-first so it works with whatever schematic
editor you prefer:

- **xschem:** export your subcircuit netlist (`Netlist` → `.spice`), copy the
  `.subckt ... .ends` block into `dut/dut.cir`, and point `design.toml` at it.
- **KiCad / LTspice:** export a SPICE netlist for your block, wrap it in a
  `.subckt`, and keep stimulus sources in `tb/*.cir`.
- **Cadence Virtuoso:** export a CDL/Spectre/SPICE subcircuit netlist (and an
  extracted netlist as `designs/post_layout/` alongside `designs/schematic/` to
  compare pre- vs post-layout with `averif compare`).
- **Open PDK (IHP SG13G2):** follow
  [`examples/pdk/ihp_sg13g2/README.md`](../examples/pdk/ihp_sg13g2/README.md) to
  compile the PSP103 OSDI models with `openvaf-r`, then run
  `examples/ihp_ota_basic` or `examples/ihp_comparator_adv`.

## Where to go next

- [`docs/user_guide.md`](user_guide.md) — full `spec.py` reference, multi-engine
  ngspice/VACASK/Spectre usage, and Python API.
- [`docs/measures.md`](measures.md) — writing custom `@measure` functions,
  `SyntheticContext`, and the full `averif.lib` catalog.
- [`docs/typical_workflow.md`](typical_workflow.md) — smoke → optimize →
  compare → signoff loop (for solo designers and AI-assisted sizing).
