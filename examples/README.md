# Examples

The first project is not in this directory. `averif init hello` writes an RC
low-pass that runs on stock ngspice. `averif init amp --template ota` writes
a level-1 MOS amplifier. 

The projects below are the runnable examples.

- **`cmos_inverter/`** — Smallest useful demo: PMOS/NMOS inverter with a
  20 fF load (CL drawn on the RNL schematic) on generic Level-1 models
  (no PDK/OSDI). Three timing checks
  (`rise_time` / `fall_time` / `propagation_delay` < 100 ps across tt/ss/ff)
  in [`spec.py`](cmos_inverter/spec.py) / [`measures.py`](cmos_inverter/measures.py),
  with separate zoomed rise/fall `@figure` plots.
  This is the example featured in the root README.
- **`vacask_native/`** — Minimal pure-native VACASK (`.sim`) demo (**no CADNIP,
  no PDK, no OSDI, file-less `nominal` corner**). Uses VACASK's built-in
  `resistor.osdi`/`capacitor.osdi` and `vccs` to run an RC low-pass AC sweep
  (`BW1`, `lib.bandwidth_3db`) and a native `acstb` loop-gain stability bench
  (`PM1`, `lib.phase_margin`) on any VACASK binary.
- **`ota_full_flow/`** — Self-contained Level-1 5T OTA full-flow reference
  (`ota_5t` + `ota_5t_wide`, **no PDK / no OSDI required**). Exercises every
  portable SPICE analysis (`.op`, `.ac`, `.noise`, `.dc`, `.tran`, PSRR, CMRR,
  local-mismatch MC bisection, `ctx.need`, `@figure`, `@analytic`) across
  `ngspice`, `vacask` (with Cadnip), and `spectre`, plus Spectre-native
  `stb`/`iprobe` (`tb/stb.scs`).
  Backed by the dual-engine full-flow test suite in `tests/test_full_flow.py`.

The IHP SG13G2 projects below use the Open PDK subset in `pdk/ihp_sg13g2/`.
ngspice and VACASK MOS models share one compiled `osdi/psp103*.osdi` directory
(compiling with VACASK 0.4's bundled `openvaf-r`, OSDI 0.5, works for both
`ngspice-47` and `vacask 0.4`). `averif doctor` prints the `openvaf-r`
commands; [iic-osic-tools](https://github.com/iic-jku/iic-osic-tools) also
ships `openvaf-r`. Spectre uses `ahdl_include` and does not need the OSDI
files.

For the smoke → sweep → signoff loop, see
[`../docs/typical_workflow.md`](../docs/typical_workflow.md).

1. **`pdk/ihp_sg13g2/`** — Minimal Open-PDK subset (LV MOS libs + PSP VA,
   diodes, HBT, corner wrappers for `.cir` ngspice, `.sim` VACASK, `.scs`
   Spectre). ngspice and VACASK share compiled `osdi/psp103*.osdi` (see root
   `README.md` / PDK `README.md`). Spectre uses `ahdl_include` instead.
2. **`ihp_ota_basic/`** — 5-transistor differential OTA (multi-design demo):
   - Layout: shared `dut/` / `tb/` / `analyses/` / `spec.py` / `project.toml`,
     with `designs/ota_5t/` and twin `designs/ota_5t_wide/` (`dut/dut_wide.cir`,
     `based_on = "ota_5t"`). Comparator stays flat `design.toml`.
   - `spec.py` calls built-in `averif.lib` measures directly (zero custom
     `measures.py` boilerplate).
   - Combines a portable SPICE testbench (`tb/ac_op.cir`, runs on `ngspice`)
     with a Spectre-native stability testbench (`tb/stb.scs` using `iprobe` for
     `stb`, auto-routed to `spectre`).
3. **`ihp_comparator_adv/`** — Dynamic StrongARM latched comparator
   (`latched_comparator`):
   - Same `dut/` + `tb/` + `analyses/` layout (`dut/dut.cir`, `tb/latch.cir`,
     `tb/recovery.cir`). Real IHP LV MOS netlist (not a placeholder).
   - `measures.py`: `input_offset` (`ctx.bisect`), `prop_delay` /
     `overdrive_recovery` (`ctx.need` + marks).
   - Engines: `--sim fake` is an analytic stand-in (the scorecard says
     `synthetic data`; C1 intentionally fails the 100 ps limit); `--sim ngspice`
     evaluates on OSDI (C1/R1 may **FAIL** honestly on the calibrated cards).
   - `tests/test_measures.py` uses `SyntheticContext` (no simulator license).
4. **`ihp_pixel_fe/`** — Timepix3-style hybrid pixel front-end (`pixel_fe`):
   - CSA with Krummenacher feedback, three-stage discriminator with a 5-bit
     trim DAC, digital polarity; biases from column DACs; PDK devices only.
   - Measures with bisections and searches: global threshold calibration,
     per-pixel test-pulse equalization in Monte Carlo, ToT/ToA, ENC.
   - ngspice signoff **PASS** (R1 53.4 eV).
     See [`ihp_pixel_fe/README.md`](ihp_pixel_fe/README.md).
