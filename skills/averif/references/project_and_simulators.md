# Project Layout, Netlists, and Simulator Portability

## Directory Layouts

Use **flat** (`design.toml` at project root) **or** **multi-design** (`designs/<name>/design.toml`) — never both.

```
my_project/
├── project.toml            # simulator default, corners, store path, slots
├── design.toml             # (or designs/<name>/design.toml)
├── spec.py                 # Spec("...") + spec.check(...)
├── measures.py             # optional custom @measure functions
├── dut/dut.cir             # untouched DUT (.subckt ... + optional * @RNL; or dut.sim for native VACASK)
├── tb/                     # native SPICE (.cir), VACASK (.sim), or Spectre (.scs) testbenches
├── analyses/               # native analysis statements (dcop.cir, ac.sim, stb.scs, ...)
├── models/                 # corner wrappers (.cir / .sim / .scs)
└── tests/test_measures.py  # fast SyntheticContext unit tests
```

## `project.toml`

```toml
[project]
name = "my_amp"

[simulator]
default = "ngspice"          # ngspice | vacask | spectre | fake
# setup = "~/sim_setup.sh"   # optional shell script sourced before launch
max_jobs = 1                 # shared concurrency limit
slots_dir = "~/.averif/slots"
timeout = 600                # seconds per process; 0 disables averif's limit

[simulator.vacask]
# num_threads = 1
# blas_threads = 1

[simulator.spectre]
# verilog_a = ["va/model.va"]
# license_check = "./check_license.sh"
# license_check_timeout = 1800

[corners]
default = ["tt"]
[corners.files]              # use portable .cir paths here if shared
tt = "models/tt.scs"
ss = "models/ss.scs"
ff = "models/ff.scs"

[corners.ngspice.files]      # omit when both engines use the same files
tt = "models/tt.cir"
ss = "models/ss.cir"
ff = "models/ff.cir"

[corners.vacask.files]       # optional VACASK-native corner wrappers (.sim)
tt = "models/tt.sim"
ss = "models/ss.sim"
ff = "models/ff.sim"

[store]
path = "store"
```

### Simulator failures and timeouts

- **Convergence:** averif runs each ngspice deck once. An abort leaves dependent checks `NOT_EVALUATED`; averif never retries with a different integration method or `gmin`. Set convergence options explicitly in the analysis deck or the simulator's `options` table. Unset tuning options and `[simulator.ngspice].num_threads` retain simulator defaults.
- **Process timeout:** `[simulator].timeout` defaults to 600 seconds. Spectre adds its native license queue allowance (`AVERIF_SPECTRE_LICENSE_WAIT`, default 1800 seconds) to a nonzero limit. Setting `timeout = 0` disables averif's process deadline, not Spectre's queue limit.
- **Optional Spectre license check:** before an uncached launch, averif runs the trusted `license_check` executable from the project root without arguments. Exit `0` launches the job, `1` releases the slot and retries, and any other exit fails the job. `license_check_timeout` is a separate budget (default 1800 seconds) from the first probe through retries. A missing script, a probe exceeding 10 seconds, or an expired budget leaves dependent checks `NOT_EVALUATED`. The hook does not reserve a license.

## `design.toml`

```toml
name = "my_amp"
description = "5T differential OTA"
netlist = "dut/dut.cir"
# based_on = "ota_5t"        # optional, for multi-design variants

[testbenches]
tb_ac   = "tb/ac_op.cir"
tb_stb  = "tb/stb_tian.cir"  # portable Tian loop-gain bench (ngspice + VACASK + Spectre)
# tb_stb = "tb/stb.sim"      # VACASK-native acstb (auto-routed to vacask; no CADNIP needed if DUT is .sim)
# tb_stb = "tb/stb.scs"      # Spectre-native stb/iprobe (auto-routed to spectre)

[analyses]
dcop   = "tb_ac"
ac     = "tb_ac"
ac_stb = "tb_stb"

[roles]
input_p = "inp"
input_n = "inn"
output  = "out"
supply  = "Vdd:p"            # branch current notation; adapter translates per engine

[parameters]
temperature = "27"
vdd = "1.8"
vcm = "0.9"
ibias = "10u"
cload = "1p"
```

## `{name}` Substitution & Simulator Rules

- Only plain identifier `{name}` placeholders are substituted (params from `design.toml` + resolved roles + `temperature`). No Jinja2 expressions or conditionals.
- **Portable `.cir` testbenches** run on `ngspice`, `vacask` (VACASK 0.4+ with Cadnip foreign parsers), and `Spectre` (`simulator lang=spice` wrapper is added automatically by the Spectre adapter).
- **Inside SPICE `.subckt` definitions**, avoid `{param}` braces on element values (e.g. write `Ibias vdd nbias ibias`, not `{ibias}`) — Spectre rejects braced subcircuit parameter references inside `simulator lang=spice`.
- **Native `.sim` benches** (such as VACASK `acstb`) are automatically routed to `vacask`.
- **Spectre-only `.scs` benches** (such as `stb` with `iprobe`) are automatically routed to `spectre`; under `--sim ngspice` or `--sim vacask` they are honestly marked `NOT_EVALUATED`.
- **ngspice / VACASK + OSDI (e.g., IHP SG13G2 PSP103VA):** compiled `.osdi` files live in `examples/pdk/ihp_sg13g2/osdi/` or `$AVERIF_OSDI_DIR`; compiling with VACASK 0.4's bundled `openvaf-r` (OSDI 0.5) produces a single shared `osdi/` directory usable by both `ngspice-47` and `vacask 0.4`.
- **Spectre + Verilog-A:** configure `[simulator.spectre].verilog_a = ["va/model.va"]` (emits `ahdl_include` automatically) or include in corner `.scs` files (`TYPE` on the **model** card, not the instance); compiled AHDL cache is shared in `store/ahdlcmi/`.
- **Spectre save modes & bus names:** selective `save=[...]` is the default (angle-bracket bus nets like `"pixel.trimbit<0>"` are escaped automatically to `\<0\>` in `top.scs` and read back unescaped). For full-net debugging, `save=["allpub"]` emits `saveOptions options save=allpub` (public schematic nets, smaller PSF) and `save=["all"]` / `save=["*"]` emits `save=all`.
- **Spectre chunked Monte Carlo:** non-bisect MC checks group draws into chunks of `MonteCarlo.chunk` (default `25`) using `numruns=<chunk> firstrun=<start>`, producing bit-exact realizations per sample while cutting Spectre startup overhead. Bisection (`ctx.bisect()`) automatically runs single-draw (`numruns=1`) so trial parameters never waste extra draws.
- **Spectre `mos1` noise:** set `tox=...` on Level-1 models and `noisemod=3` in `.scs` cards to match SPICE3/ngspice flicker+thermal noise equations.

## Portable Loop-Gain Stability (Tian Method)

For unity-gain (or feedback) loop-gain & phase margin on **both** `ngspice` and `Spectre`, break the feedback loop with a 0 V `Vinj` in series and an `Iinj` current source to ground at the probe node:

```spice
* tb/stb_tian.cir
Vdd vdd 0 {vdd}
Vinp inp 0 {vcm}
Xdut inp inn out vdd 0 my_ota ibias={ibias}
Cload out 0 {cload}
Vinj inn out DC 0 AC {ac_v}
Iinj 0   inn DC 0 AC {ac_i}
```

Add `ac_v = "0"`, `ac_i = "0"` under `[parameters]` and `loop_v = "inn"`, `loop_i = "Vinj:p"` under `[roles]` in `design.toml`, then in `spec.py`:
```python
spec.check(
    id="PM1",
    text="Unity-gain phase margin > 60 deg",
    measure=lib.tian_phase_margin,
    args={"voltage": "role:loop_v", "current": "role:loop_i", "analysis": "ac_stb"},
    limit=gt("60 deg"),
)
```
`lib.tian_phase_margin` automatically runs the two AC injections (`ac_v=1, ac_i=0` and `ac_v=0, ac_i=1`), computes exact bidirectional Tian loop gain \(T(j\omega)\), and attaches a Bode plot figure.

## Schematics via RNL (`* @RNL` 0.4)

Add `* @RNL` 0.4 comment records inside `dut/*.cir`. When `rnl` is on `PATH`, `averif run` / `averif report` automatically renders `assets/schematic*.svg` and embeds it in `scorecard.md`. If `rnl` is absent, `averif` warns and continues. Use the companion `rnl` skill (or `https://github.com/rich-netlist/rnl`) for exact RNL 0.4 syntax and packages.
