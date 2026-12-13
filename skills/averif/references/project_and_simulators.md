# Project Layout, Netlists, and Simulator Portability

## Directory Layouts

Use **flat** (`design.toml` at project root) **or** **multi-design** (`designs/<name>/design.toml`) — never both.

```
my_project/
├── project.toml            # simulator default, corners, store path, slots
├── design.toml             # (or designs/<name>/design.toml)
├── spec.py                 # Spec("...") + spec.check(...)
├── measures.py             # optional custom @measure functions
├── dut/dut.cir             # untouched DUT (.subckt ... + optional * @RNL)
├── tb/                     # native SPICE (.cir) or Spectre (.scs) testbenches
├── analyses/               # native analysis statements (dcop.cir, ac.cir, ...)
├── models/                 # corner wrappers (tt.cir/ss.cir/ff.cir or .scs)
└── tests/test_measures.py  # fast SyntheticContext unit tests
```

## `project.toml`

```toml
[project]
name = "my_amp"

[simulator]
default = "ngspice"          # ngspice | spectre | fake

[corners]
default = ["tt"]
[corners.files]              # single path, or per-simulator table
tt = { ngspice = "models/tt.cir", spectre = "models/tt.scs" }
ss = { ngspice = "models/ss.cir", spectre = "models/ss.scs" }
ff = { ngspice = "models/ff.cir", spectre = "models/ff.scs" }
# Or portable .cir shared by both simulators:
# nominal = "models/nominal.cir"

[store]
path = "store"

[slots]
slots_dir = "~/.averif/slots"
[slots.limits]
ngspice = 8
spectre = 1
```

## `design.toml`

```toml
name = "my_amp"
description = "5T differential OTA"
netlist = "dut/dut.cir"
# based_on = "ota_5t"        # optional, for multi-design variants

[testbenches]
tb_ac   = "tb/ac_op.cir"
tb_stb  = "tb/stb_tian.cir"  # portable Tian loop-gain bench (ngspice + Spectre)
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
- **Portable `.cir` testbenches** run on both `ngspice` and `Spectre` (`simulator lang=spice` wrapper is added automatically by the Spectre adapter).
- **Inside SPICE `.subckt` definitions**, avoid `{param}` braces on element values (e.g. write `Ibias vdd nbias ibias`, not `{ibias}`) — Spectre rejects braced subcircuit parameter references inside `simulator lang=spice`.
- **Spectre-only `.scs` benches** (such as `stb` with `iprobe`) are automatically routed to `spectre`; under `--sim ngspice` they are honestly marked `NOT_EVALUATED`.
- **ngspice + OSDI (e.g., IHP SG13G2 PSP103VA):** unquoted `pre_osdi` paths; compiled `.osdi` files live in `examples/pdk/ihp_sg13g2/osdi/` or `$AVERIF_OSDI_DIR`.
- **Spectre + Verilog-A:** uses `ahdl_include` via corner `.scs` files (`TYPE` on the **model** card, not the instance); compiled AHDL cache is shared in `store/ahdlcmi/`.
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
