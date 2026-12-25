# IHP SG13G2 — minimal Open-PDK subset for `averif`

Apache-2.0 from [IHP-Open-PDK](https://github.com/IHP-GmbH/IHP-Open-PDK). LV MOS
corners, MIM capacitors (`cap_cmim`), diodes, HBT, PSP Verilog-A / OSDI.

## Layout

```
ihp_sg13g2/
  tt.scs  ss.scs  ff.scs  mc.scs   # Spectre corners (generated)
  tt.cir  ss.cir  ff.cir  mc.cir   # ngspice corners (.lib sections)
  tt.sim  ss.sim  ff.sim  mc.sim   # VACASK corners (generated)
  models/                          # ngspice libs (cornerMOSlv, diodes, …)
  upstream/xyce/                   # Xyce Open-PDK sources → Spectre & VACASK generators
  scripts/gen_spectre_corners.py
  scripts/gen_vacask_corners.py
  verilog-a/psp103/                # PSP VA (Spectre ahdl_include / OpenVAF)
  osdi/                            # compiled psp103*.osdi (shared by ngspice & VACASK)
```

| Simulator | Corner entry | Device models |
| :--- | :--- | :--- |
| **Spectre** | `tt.scs` / `ss.scs` / `ff.scs` / `mc.scs` | Cadence ahdl `PSP103VA` (generated) |
| **ngspice** | `tt.cir` / `ss.cir` / `ff.cir` / `mc.cir` | `models/cornerMOSlv.lib` + OSDI |
| **VACASK** | `tt.sim` / `ss.sim` / `ff.sim` / `mc.sim` | `osdi/psp103.osdi` (generated from `upstream/xyce`) |

Spectre `mc.scs` keeps tt-baked models × process scale multipliers (`statistics
process`, σ from `models/sg13g2_moslv_stat.lib`) plus local mismatch matching
ngspice `mos_tt_mismatch`: Pelgrom Vth (`delvto_mm` → series gate
`A/sqrt(m*w*l*1e12)`), Pelgrom mobility (`factuo_mm` → `W*=(1+A/√…)`), and
absolute `dw`/`dl` on W/L. The Spectre adapter wraps analyses in
`montecarlo numruns=1 firstrun=<sample> seed=… variations=<from MonteCarlo>` so
each MC sample (and its bisection trials) shares one realization. Default in
`spec.py` is `variations="mismatch"`; `process` / `all` are Spectre-only.

`mm_ok` switches local mismatch per instance in both simulators. MOS default
to `mm_ok=1` (pass `mm_ok=0` for shared periphery devices such as column bias
diodes); `cap_cmim` follows upstream and defaults to `mm_ok=0`, so matched
capacitors pass `mm_ok=1`.

### MIM capacitors

`cap_cmim (PLUS MINUS) w=… l=…` is the upstream `cmim` (1.5 fF/µm² area +
40 aF/µm perimeter, 55 mΩ series). ngspice reads `models/capacitors_cmim.lib`
through `models/cornerCAP.lib` (`cap_typ` in `tt/ss/ff.cir`, `cap_typ_mismatch`
in `mc.cir`; `cap_bcs` / `cap_wcs` are the upstream capacitance corners).
Spectre gets the same subckt from `gen_spectre_corners.py`, with mismatch
`1 % / sqrt(w·l in µm²)` (`mm_cmim`) in `mc.scs`. Process corners keep the
typical capacitance.

## Why not include `upstream/xyce/cornerMOSlv.lib` in Spectre?

That file is the **parameter source**, but Spectre cannot load it as a model file:

1. Xyce uses `YPSP103_VA`; Spectre needs ahdl `PSP103VA`
2. Parm cards use lowercase names + expressions with instance vars (`w`,`l`,`ng`,
   `pre_layout`, `?:` ternaries) that Spectre model cards reject
3. So `scripts/gen_spectre_corners.py` **evaluates** `mos_tt|ss|ff` × parm into
   numeric `tt.scs` / `ss.scs` / `ff.scs`

ngspice **does** use `models/cornerMOSlv.lib` directly via `tt.cir` etc.

```bash
./venv/bin/python examples/pdk/ihp_sg13g2/scripts/gen_spectre_corners.py
./venv/bin/python examples/pdk/ihp_sg13g2/scripts/gen_vacask_corners.py
```

## OSDI (ngspice + VACASK)

Compile once into this tree. Using `openvaf-r` bundled with **VACASK 0.4** (OSDI 0.5)
produces a single `osdi/` directory that works for **both** `ngspice-47` and `vacask 0.4`:

```bash
mkdir -p examples/pdk/ihp_sg13g2/osdi
openvaf-r -D__NGSPICE__ --target_cpu generic \
  -o examples/pdk/ihp_sg13g2/osdi/psp103.osdi \
  examples/pdk/ihp_sg13g2/verilog-a/psp103/psp103.va
openvaf-r -D__NGSPICE__ --target_cpu generic \
  -o examples/pdk/ihp_sg13g2/osdi/psp103_nqs.osdi \
  examples/pdk/ihp_sg13g2/verilog-a/psp103/psp103_nqs.va
```

## Smoke

```bash
cd examples/pdk/ihp_sg13g2
ngspice -b smoke_mos.cir          # needs osdi/*.osdi above
# Spectre: include tt.scs in a tiny deck, with spectre on PATH
```
