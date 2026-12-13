# Roadmap

Below is the prioritized roadmap covering release readiness, the learning
path, IC verification gaps, and the deferred M5 viewer. The framework skill
ships with the package (`skills/averif/SKILL.md`, `averif skill install`),
and the dual-engine full-flow suite is done (`tests/test_full_flow.py`).


## For adoption (AI and contributors)

1. **Project skill snippet.** `averif skill install` already writes the framework skill. Still open: `averif agent install` writing a short `AGENTS.md` / `CLAUDE.md` section into a user's project — file roles, the smoke → signoff loop, how to read `scorecard.yaml` and the exit codes, and the rules (never weaken a limit, never optimize past `not_evaluated`, check `provenance.synthetic` because a fake-engine PASS still exits 0).
2. **Bug reports.**
   - A new exit code (4) for internal crashes.
   - `averif bug-report`, writing a redacted `bug_report.md` with no netlists, models or paths.
   - The skill rule: show the draft to the user, search for duplicates, run `gh issue create` only after an explicit yes.
   - `.github/ISSUE_TEMPLATE/bug.yml` with a "no NDA or PDK data" checkbox.
3. **CI.** Nox sessions are ready (`noxfile.py`: bare `nox` = unit + ngspice + examples on ngspice, Spectre opt-in only and structurally excluded by `tests/conftest.py`). Remaining: a GitHub Action running bare `nox` on an ngspice image with compiled OSDI (fake, templates, IHP examples). Spectre tests stay local — no license in CI.
4. **Docs site.** mkdocs with mkdocstrings on GitHub Pages, the learning path below (glossary, circuit ladder, OTA worksheet), a tutorial that grows the RC example (sweep, Monte Carlo, keep/compare), and a short "Compared to CACE" section.

## What Is Still Missing for Full IC Flows (ngspice + Spectre)

Current capability matrix for analog/mixed-signal signoff across both engines:

| Capability | ngspice | Spectre | Notes / Gap |
| :--- | :--- | :--- | :--- |
| Portable `.cir` decks (`.op`, `.dc`, `.ac`, `.tran`, `.noise`) | Done | Done | Same `spec.py` / `design.toml` runs on both |
| Stability / loop gain | Done (Tian `.cir`) | Done (`stb` + Tian `.cir`) | `lib.tian_phase_margin` runs on both; Spectre `stb`/`iprobe` also supported |
| Device operating point (`gm/Id`, `Vdsat`, region) | Done (`run.oppoint()`) | Done (`dcOpInfo`) | `run.oppoint()`, `lib.min_saturation_margin`, `averif sim --devices`; transient SOA & schemdraw OP annotation planned |
| Default worst-case waveform PNGs (`marks` overlaid) | Done | Done | Auto-rendered when no custom `@figure` exists |
| Monte Carlo `mismatch` (per-sample) | Done | Done | Need `mc_runs=chunk` batching, `mean-3std`, `cpk`, per-PVT grouping |
| Monte Carlo `process` / `all` | Missing | Done | ngspice adapter currently rejects `process` and `all` |
| Multi-corner CLI (`--corner tt,ss,ff`) | Missing | Missing | Single `--corner` only today |
| Post-layout (PEX / DSPF) flow | Partial | Partial | Multi-design layout works; need DSPF include + documented PEX test |
| Spectral / distortion (`FFT`, `THD`, `SNDR`, `SFDR`) | Missing | Missing | Need `Wave` FFT/distortion helpers |
| RF / Periodic (`pss`, `pnoise`, `pac`, `trannoise`) | N/A | Missing | Spectre adapter & PSF support planned |
| Dual-engine end-to-end full-flow pytest suite | Done | Done (when licensed) | `examples/ota_full_flow` + `tests/test_full_flow.py` (ngspice, Spectre, correlation) |

Prioritized gaps for full analog/mixed-signal signoff flows tested on both
ngspice and Spectre:

1. **Dual-engine end-to-end full-flow test suite — done.** `tests/test_full_flow.py` covers plan → run (smoke/opt/signoff) → sim → sweep → compare (including ngspice vs Spectre) → why → `check --from` → report → publish → cache gc, on `examples/ota_full_flow`. Spectre cases skip without a license.
2. **Operating-point & SOA extensions (`run.oppoint()`):**
   - Base `run.oppoint() -> OpPoint` (ngspice `show` + Spectre `dcOpInfo`), `lib.min_saturation_margin`, and `averif sim --devices` are implemented.
   - Next: DC/transient Safe Operating Area (max `Vds`/`Vgs`/`Vgd`) helpers across PVT, and optional `schematic.py` operating-point annotation (`M4`).
3. **Beginner & CLI ergonomics (deferred quick wins):**
   - **Parent-directory `project.toml` discovery** (like `git`): running `averif run` / `sim` / `show` from subdirectories (`dut/`, `tb/`) walks up to find the project root.
   - **Quiet progress for tiny runs:** hide `slot_wait / nodes` scheduler lines when running 1–2 quick local sims (unless `--verbose` or slow).
   - **Front-door polish (`README.md` & `averif doctor`):** open `README.md` on the human first hour (`docs/getting_started.md`, `averif init hello`) and put the AI-agent pitch after that. Split `averif doctor` into **Required** (`ngspice`, `matplotlib`) vs **Optional** (`rnl`, `spectre`, `osdi`) with platform install hints for `ngspice` (macOS/Ubuntu/WSL).
4. **Monte Carlo signoff completeness:**
   - Add `stat="mean-3std"` (needed for lower-bounded specs like minimum gain or phase margin), `cpk` computation (field already declared on `MonteCarlo`), quantile/yield stats (`p01`/`p99`), and honor arbitrary `ci` confidence levels (currently hardcoded to 95%).
   - Group MC statistics per PVT condition when `mc=` is combined with `corners`/`over` instead of pooling distinct temperatures into one distribution.
   - Implement `mc_runs=chunk` batch execution for non-bisection MC measures, and add ngspice support for `variations="process"` / `"all"` (currently `"mismatch"` only).
5. **Multi-corner CLI, PVT presets, and post-layout (PEX) flow:**
   - Multi-corner CLI override: `--corner tt,ss,ff` (and named PVT corner-set helpers in `spec.py` so checks do not duplicate supply × temp × process matrices).
   - Invocation-pinned `check --from`: snapshot `spec.py` / `design.toml` metadata or pin parameters so `check --from` does not drift when workspace files change.
   - Documented & tested **post-layout (PEX) flow**: `designs/schematic/` + `designs/post_layout/` (`based_on = "schematic"`), `dspf_include` (Spectre) / extracted `.cir` (ngspice), and `averif compare schematic_signoff post_layout_signoff`.
6. **Mixed-signal / RF analyses & `Wave` / `averif.lib` extensions:**
   - Spectral/distortion helpers on `Wave` (`fft`, coherent windowing, `thd_db`, `sndr_db`, `sfdr_db`, `enob`) for ADCs, DACs, and linear amplifiers.
   - Spectre RF analyses (`pss`, `pnoise`, `pac`) and transient noise (`trannoise`) for switched-capacitor blocks, oscillators, PLLs, and clocked comparators.
7. **Wire already-parsed config & CLI hooks:**
   - Source `[simulator].setup` before launching simulator subprocesses when set.
   - Pass `[simulator.spectre].verilog_a` as `ahdl_include` statements.
   - Register project-defined `[units]` into `averif.units` so checks can write limits like `lt("3 keV")` directly.
   - Validate or use `[sizing]` min/max bounds in `averif sweep` / external optimizer helpers.
   - Add `--max-jobs N` CLI flag to `averif run` / `averif sweep` (currently env var `AVERIF_MAX_JOBS` or `project.toml`).
8. **Examples polish:**
   - Retune the IHP OTA so S1 can pass on calibrated models. Until that lands, docs should name `examples/ota_full_flow` and `examples/ihp_comparator_adv` as the green references, and label the ~23 dB vs 38 dB S1 miss as the model.
   - Pixel front-end: diagnose the ngspice R1/C1 failure at 3 keV on one Monte Carlo pixel, and include discriminator noise in the ENC budget. State the current ngspice signoff result in the example README until the engines agree on this block.
9. **Learning path (beginner analog).** The first hour (`docs/getting_started.md`) jumps from an RC filter to a 5T OTA and then to signoff vocabulary. Add the rungs a new designer needs before PVT and Monte Carlo:
   - **Glossary, one page, before `project.toml`.** `roles`, testbench vs analysis, `SAT` / `TRI` / `OFF`, corner, and why `NOT_EVALUATED` is not a pass.
   - **Circuit ladder on Level-1 MOS, each with the hand result next to the simulated number.** Diode-connected device (`Id = ½·kp·W/L·Vov²`), common-source (`Av ≈ gm·ro`), current mirror, differential pair, then the 5T OTA (`GBW ≈ gm/(2π·CL)`, `Iq ≈ 2·Ibias`).
   - **OTA starter worksheet** in the `ota` template README: expected gain, `gm/Id`, headroom, and which device leaves saturation first when `ibias` rises. The template currently lists S1–P1 and no expected numbers.
   - **Guided fail on the OTA**, matching the RC `--set r=2k` exercise: shorten the tail until `OP1` leaves `SAT`, then read `averif why OP1` together with `averif sim --analysis dcop --devices`.
   - **Lab loop without a new check.** `getting_started` section 4 should lead with `averif sim --analysis dcop --devices` and `averif sim --analysis ac --set … --plot` (change `L` or `ibias`, replot the Bode curve) before `averif run`.
   - **Phase margin in two steps.** The starter `PM1` should be open-loop Bode phase. Leave Tian dual injection and Spectre `stb`/`iprobe` to `examples/ota_full_flow`.
   - **Readable teaching netlists.** Keep the electrical SPICE contiguous. The OTA `dut.cir` is ~15 SPICE lines and ~60 lines of `@RNL` inside the subcircuit; move the drawing records to a sidecar or below `.ends` so the circuit is what you see first. `getting_started` should say to stop at section 4, and that `examples/ihp_pixel_fe` is not the second project.

## Small loose ends

- **`psrr` and `cmrr` assume a 1 V AC source.** They have no `in_p` / `in_n` the way `dc_gain` and `gain_bandwidth` now do.
- **`value_at` still interpolates linearly in frequency.** Only `crossing` uses log frequency. Neither warns when asked for a frequency outside the sweep (`bandwidth_3db`'s 10 Hz reference silently clamps to the first point).
- **An empty `[corners]` table is an error.** It falls back to a default corner `tt` and fails with "unknown corner 'tt'". Omitting the table works, and the error message should say so.
- **`offset_bisection` is voltage-only.** A unit-generic bisection helper in `averif.lib` would cover currents, bias voltages, and trim codes.
- **`averif sweep` exits non-zero when any grid point misses a limit.** `--as` still labels that invocation, but `sweep && keep` does not run. Say this in `averif sweep --help`. The `;` workaround is only in `docs/typical_workflow.md`.

## Explicit non-goals

These came up in review and are decided. They are not gaps.

- No numeric optimizer inside averif. Sweeps stop at a sensitivity table; an external script may call the Python API.
- No schematic editor and no ADE state import. Virtuoso and xschem stay the authoring source. The flow starts from an exported subcircuit.
- The first viewer demo does not include a full ViVA calculator, schematic editing, or a compare tab (see below).

---

# Integrated viewer plan (deferred) — local UI

**Status:** Saved for later — not implementing yet. Think through UX/stack.

Related: [`architecture.md`](architecture.md) §12.2 / §18 M5 / §19; stubs in
`src/averif/viewer/`.

## Direction

Evolve `averif view` into a **local** FastAPI + **vendored uPlot** waveform
browser (Cadence ViVA–inspired), not Plotly/CDN.

- Bind `127.0.0.1`, random URL `?token=`
- Zero external CDN (vendor uPlot under `src/averif/viewer/static/vendor/`)
- **One viewer, pluggable tabs** — not a separate schematic app

```text
TABS = [
  { id: "scorecard", label: "Scorecard" },   # demo first
  { id: "waves",     label: "Waves" },       # demo first
  # later: schematic (rnl / OP PNG), compare, …
]
```

## Demo tabs (when built)

1. **Scorecard** (default landing) — verdict + check table from
   `scorecard.yaml`; click a row → **Waves** for that check; optional
   collapsible `scorecard.md`.
2. **Waves** — sidebar (checks / sims / signals) + uPlot + expression bar +
   measure `marks`.

### Future Schematic tab + [rich-netlist/rnl](https://github.com/rich-netlist/rnl)

Same viewer tab (shared invocation/token). Virtuoso/xschem stay authoring SoT.
Stopgap: M4 `assets/schematic_op.png`. Full rnl only if we add a rich-netlist
artifact; no second process unless it becomes a real editor (out of scope).

## Backend sketch

| Piece | Role |
| :--- | :--- |
| `viewer/server.py` | FastAPI + uvicorn; CLI `averif view` |
| `viewer/wave_api.py` | Load Wave from store `raw/` / PSF / `waves/*.npz`; decimate |
| `viewer/expr.py` | Safe `ast` whitelist → NumPy (`v`, `i`, `db20`, `deriv`, `integ`, …) |
| `GET /api/scorecard` | JSON from `scorecard.yaml` (+ markdown optional) |
| `GET /api/wave` | `x0,x1,width` → ~2k pts (minmax buckets; LTTB later) |
| `POST /api/expr` | Expression → new plottable trace |

Reuse existing readers (`sim/raw.py`, `sim/psf`, marks in results). Do not
re-parse simulator formats in JavaScript.

## Success criteria (minimal demo)

1. `averif view <inv>` with token; lands on Scorecard
2. Scorecard table; click → Waves
3. Waveform + marks + zoom refetch (small payloads) + one expression
4. Tab registry ready for Schematic/rnl later
5. Unit tests for expr + decimation

## Explicitly out of first demo

rnl integration, multi-GB PSF polish, full ViVA calculator library, compare
tab, schematic editing.
