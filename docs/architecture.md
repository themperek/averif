# Analog verification framework: architecture and implementation brief

This document is the single source of truth for `averif` contracts: layouts,
APIs, store, CLI, adapters, and milestones. Designer day-to-day use lives in
[`typical_workflow.md`](typical_workflow.md) and
[`user_guide.md`](user_guide.md). Agent ops rules live in
[`../AGENTS.md`](../AGENTS.md).

It is written so an engineer or AI agent can extend the framework without
replaying design discussions.

## Contents

1. Purpose, users, goals and non-goals
2. Principles
3. Glossary
4. Architecture overview
5. Repository layouts
6. File formats (TOML config & native netlists)
7. Python verification API (`spec.py`, `measures.py`, figures, schematic)
8. Planner and trace-mode execution
9. Executor and license slots
10. Cache and result store
11. Checks, aggregation and status
12. Deterministic reports, plots and interactive viewer
13. Command line
14. Simulator adapters (`fake`, `ngspice`, `vacask`, `spectre`)
15. Generic measure library (`averif.lib`)
16. Testing strategy
17. Multi-block scaling & porting reference designs
18. Milestones and acceptance criteria
19. Decisions and open points

### Status snapshot

| Area | Status |
| :--- | :--- |
| `plan` / `run` / `check --from` / `report` / `status` | Done |
| `averif init` (`rc`, `ota`) / `averif doctor` | Done |
| Projects without `[corners]` (file-less `nominal` corner) | Done |
| `averif sim` one-off render and run | Done |
| `--sim ngspice` \| `vacask` \| `spectre` | Done (ngspice/vacask: no Spectre-only `stb`; vacask supports native `acstb`) |
| `--sim fake` | Opt-in stand-in for the bundled OTA and comparator; scorecards labeled synthetic |
| `averif.lib` (12 measures) | Done |
| Labels, `keep`, `compare` (+ `compare.md`), `publish`, `cache gc` | Done |
| `--tags` / `--profile smoke\|opt\|signoff`, `averif sweep` | Done |
| Multi-design `designs/<name>/` | Done (`ota_5t` / `ota_5t_wide`) |
| Measure figures / analytics; RNL schematic on scorecard | Partial (M4 remainder: default wave PNGs, schemdraw OP) |
| `averif view` interactive UI | Deferred ([`roadmap.md`](roadmap.md)) |
| Multi-corner CLI list, invocation-pinned `check --from` | Open |
| Pixel frontend reference project | `examples/ihp_pixel_fe/`: ngspice signoff FAIL (one Monte Carlo pixel) |

---

## 1. Purpose, users, goals and non-goals

### Purpose

Silicon is expensive, so a design is only as good as its verification. `averif`
turns a Python specification (`spec.py`) and linear measurement procedures
(`measures.py`) into cached simulations, statistical aggregations, and
auditable pass/fail scorecards. AI agents are expected to assist in drafting
specs, measures, testbenches, and design edits, so every file must be small,
typed, and reviewable in minutes—while the framework itself uses zero AI tokens
at runtime.

### Users

- **Chip designer (primary user).** Reads scorecards, inspects waveform marks,
  adds or edits checks/measures, and iterates on sizing or topology. Knows
  SPICE/Spectre and reads Python, but is not a software engineer.
- **Verification engineer.** Owns `spec.py` limits, PVT/Monte Carlo coverage,
  companion check rules, and sign-off archives.
- **Framework developer.** Maintains simulator adapters, the planner, the
  scheduler, the store, and the viewer.
- **AI agent.** Drafts `spec.py`, `measures.py`, and testbenches on request,
  and reads `scorecard.yaml` to propose design improvements.

### Goals

1. **One language for verification:** Both requirements (`spec.py`) and
   measurements (`measures.py`) live in typed Python with IDE autocomplete,
   direct function references, and instant pre-simulation validation.
2. **Linear, readable measurements:** A measure is a single top-to-bottom
   Python function taking `ctx: Context`, with its equation in the docstring,
   marks showing what it measured, and a fast synthetic unit test.
3. **SPICE-first testbenches with Spectre extensions:** Standard testbenches
   (`tb_*.cir`) are written once in portable SPICE and run in both `ngspice`
   and `spectre`. Spectre-native testbenches (`tb_*.scs`) and analyses
   (`stb.scs`) are supported natively when needed.
4. **Automatic DAG planning & deduplication:** The planner traces `Context`
   calls to expand sweeps, resolve `ctx.need(...)` dependencies, deduplicate
   shared simulations, and check the cache before claiming any license.
5. **Content-hash caching & waveform recomputation:** Changing a circuit or
   parameter reruns only affected simulations. Editing `measures.py` recomputes
   all checks from stored waveforms (`averif check --from`) with zero
   simulations.
6. **Parallel license-capped execution:** Runs across shared license pools
   (`flock` slots) with adaptive bisection searches pinned to deterministic
   Monte Carlo samples.
7. **Deterministic artifacts + optional interactive drill-down:** Every run
   writes `results.parquet`, `scorecard.yaml`, `scorecard.md`, and static
   `assets/` plots via deterministic Python. Interactive `averif view` is
   deferred (FastAPI + uPlot; see §12.2).
8. **Honest statuses:** Missing or broken results are `"not_evaluated"`, never
   a pass and never silently a fail.

### Non-goals

- **No AI in the execution loop.** `averif` never calls an LLM during `plan`,
  `run`, `sim`, `check`, `report`, or `view`.
- **No netlist translation engine.** DUTs stay in their exported syntax
  (`.cir` or `.scs`); testbenches use `.cir` by default or `.scs` for Spectre
  features.
- **No schematic editor or replacement for Virtuoso.** Virtuoso or xschem
  stays the source of truth for schematics.
- **No built-in sizing optimizer in v1.** Sweeps and sensitivity tables come
  first; an external optimizer can call `averif` via Python or `scorecard.yaml`,
  ideally against a tagged check subset (`--tags` / `--profile`) and a full
  signoff run only at the end (see §7.1 tags / §19).
- **No hosted cloud service.** Everything runs locally or on the internal
  compute cluster; PDK and design IP never leave the machine.

---

## 2. Principles

1. **Show the work.** Measures attach visual marks (`run.mark_span`,
   `run.mark_hline`, `run.mark_vline`, `run.mark_point`) to waveforms.
   `scorecard.md` / `assets/` render them today; deferred `averif view` will
   overlay the same marks.
2. **Each file answers one question.** `project.toml` configures simulators
   and corners. `design.toml` maps netlists, testbenches, roles, and default
   parameters. `measures.py` defines *how* to measure. `spec.py` defines
   *what* is required.
3. **One linear function per measure.** A designer reads a measure from top to
   bottom: request dependencies (`ctx.need`), run simulations (`ctx.sim` or
   `ctx.bisect`), inspect waveforms (`run.wave`), attach marks, return a value.
4. **Fail fast before burning licenses.** Unknown parameters, bad role names,
   unit mismatches (`lt("100 dB")` on a `"s"` measure), and missing `{tokens}`
   raise pinpointed errors during `averif plan`.
5. **Identifier-only templating.** Netlists never use Jinja2. Only clean
   identifiers `{name}` are substituted in Python so native SPICE math like
   `{vcm + vos/2}` passes through untouched.
6. **Reproducibility.** Seeds are explicit, inputs are SHA-256 hashed, exact
   rendered decks (`top.cir` / `top.scs`) and `meta.json` are kept forever,
   while `raw/` waveforms act as a regenerable cache.
7. **Measure in Python on saved waveforms by default.** Simulator `.measure`
   or Verilog-A monitors are used only as a documented exception when raw
   waveforms would be prohibitively large, and must be cross-checked.

---

## 3. Glossary

| Term | Meaning |
| :--- | :--- |
| **Project** | A directory containing `project.toml`, one or more designs, `spec.py`, and `measures.py`. |
| **Design** | One circuit variant (`design.toml`): DUT netlist, `[testbenches]`, `[analyses]`, `[roles]`, `[parameters]`, and optional `schematic.py`. |
| **Role** | A logical signal or instance name (`"role:output_p"`, `"role:feedback_probe"`), mapped to netlist names in `design.toml [roles]`. |
| **Check** | A requirement declared via `spec.check(...)` in `spec.py`: ID, description, measure function, limit, sweep/MC space, and `requires`. |
| **Condition** | One point in a check's evaluation space: corner, parameter overrides, measure arguments, and optional `mc` sample index. |
| **Measure** | A Python function decorated with `@measure(unit=...)` taking `ctx: Context` and returning a float, bool, or `invalid(reason)`. |
| **Search** | An adaptive bisection inside a measure via `ctx.bisect(...)`, expanded into sequential simulation steps by the executor. |
| **Sim request** | An immutable description of one simulation: analysis, testbench, resolved parameters, saved signals, corner, options, and optional MC slice. |
| **Run** | One completed simulation under `invocations/.../waves/<check>/<leaf>/` (deck, `inputs.json`, `meta.json`, `sim.log`, `raw/`), indexed by `sim_hash` in `store/sim_index.jsonl`. |
| **Dataset / Wave** | Simulator-neutral waveform and operating-point view over `raw/`, exposing fluent helpers (`crossing`, `value_at`, `peak`, arithmetic). |
| **Marks** | Visual annotations (`vline`, `hline`, `span`, `point`) recorded on a `Run` and rendered on waveform plots. |
| **Invocation** | One call of `averif plan`, `run`, `check`, `compare`, `sweep`, or `sim` under `store/invocations/<timestamp>_<design>_<kind>/`. A cache hit from `sim` reuses the earlier directory. |
| **Scorecard** | The canonical summary of an invocation (`scorecard.yaml` and deterministic `scorecard.md`). |

---

## 4. Architecture overview

```mermaid
flowchart TD
  spec["spec.py<br/>Spec, spec.check, limits, sweeps, MonteCarlo, requires"] --> planner
  measures["measures.py<br/>Linear @measure functions using Context (sim, need, bisect)"] --> planner
  design["design.toml + netlists<br/>DUT (.cir/.sim/.scs), [testbenches], [analyses], [roles], [parameters]"] --> planner
  planner["Planner<br/>Expand axes, trace Context DAG, dedupe sims, check cache -> plan.md"] --> executor
  executor["Executor<br/>License-capped DAG scheduler, adaptive bisection, events.jsonl"] --> adapters
  adapters["Simulator Adapters<br/>fake, ngspice (.cir/.raw), vacask (.sim+.cir/.raw), spectre (.scs+.cir/psfbin)"] --> store
  store["Store<br/>Content-addressed runs + results.parquet + scorecard.yaml"] --> report
  report["Deterministic Report<br/>report.py -> scorecard.md + assets/*.png<br/>(averif view deferred)"]
```

Layer boundaries:

| Layer | Knows | Must not know |
| :--- | :--- | :--- |
| `spec.py`, `design.toml` | Requirements, limits, roles, parameters, testbench map | Simulator CLI flags or binary raw formats |
| `measures.py`, `averif.lib` | `Context` API, `Wave` math, roles, conditions | Scheduler threads, license locks, store paths |
| `planner.py` | `Spec`, `Design`, trace-mode `Context`, cache index | How to invoke simulator subprocesses |
| `executor/` | DAG nodes, `SimRequest`, adapters, `flock` slots, `events.jsonl` | Measurement equations or Markdown formatting |
| `sim/<name>.py` | One simulator's syntax, deck rendering, CLI, and output parser | `Spec`, `Check`, or aggregation rules |
| `store/` | SHA-256 hashing, `sim_index.jsonl`, invocation `waves/`, `results.parquet`, `scorecard.yaml` | Simulator syntax |
| `report.py`, `viewer/` | `scorecard.yaml`, `results.parquet`, `Dataset`, figures, `schematic.py` | Simulator syntax or planner internals |

---

## 5. Repository layouts

### 5.1 Framework package (`averif`)

```text
averif/
  pyproject.toml
  AGENTS.md
  CONTRIBUTING.md
  docs/
    architecture.md
    typical_workflow.md
    user_guide.md
    measures.md
    roadmap.md             Release checklist, IC/dual-engine roadmap, and deferred M5 viewer plan
  src/averif/
    __init__.py            Public API exports (Spec, MonteCarlo, gt, lt, measure, Context, plan, run, sweep, simulate, register_simulator, …)
    api.py                 High-level Python API facade (plan, run, sweep, simulate, RunResult)
    cli.py                 CLI entry point (section 13)
    init.py                `averif init`: copy a starter project from templates/
    doctor.py              `averif doctor`: ngspice, Spectre, rnl, matplotlib, OSDI checks
    templates/             rc (RC low-pass) and ota (level-1 5T OTA) starter projects
    units.py               SI prefix parsing ("100f", "10m", "V/us") and unit conversion/formatting
    config.py              project.toml schema & loader (with strict unknown-key validation)
    design.py              design.toml schema, role resolution & validation
    spec.py                Spec, Check, Limit, MonteCarlo, signature/unit validation
    measure.py             @measure, Context (real + trace modes), Run, Wave, marks, invalid()
    filters.py             --tags / --profile smoke|opt|signoff & filter formatting
    sweep.py               averif sweep --vary … (shared invocation/store/slots/timer)
    render.py              Identifier-only {name} template substitution & include collection
    planner.py             Condition expansion, trace-mode DAG construction, dedupe, plan.json & plan.md
    checks.py              Check aggregation, margins, requires propagation, verdict & exit codes
    reasons.py             One-line failure reasons (log tail → error line, filename only)
    why.py                 `averif why`: failing conditions, deduped reason, sim log
    explore.py             `averif sim`: one analysis via SimExecutor, waves or operating point
    report.py              Deterministic scorecard.yaml & scorecard.md + matplotlib assets/ renderer
    schematic.py           RNL render helper; optional OpPoint / schemdraw path
    testing.py             SyntheticContext, SyntheticWave, and project test helpers
    executor/
      scheduler.py         In-process DAG scheduler with adaptive bisection nodes
      sim_runner.py        Unified SimExecutor and SingleFlight cache/slot/event orchestration
      slots.py             Cross-process license slots via fcntl.flock
      local.py             Local subprocess runner
      events.py            events.jsonl writer, reader (iter_events/load_events), and progress reporter
      timing.py            timing.md summary from events.jsonl durations
    store/
      hashing.py           Recursive input hashing, mtime/size cache (hashes.json), atomic writes
      invocations.py       Invocation naming, resolution, git provenance, design/measure hashes
      runs.py              sim_index.jsonl, waves/ trees, raw/ garbage collection
      table.py             results.parquet writer and sims-column unpacking
      wave_links.py        Named waves/<check>/<leaf>/ allocation and slugify helpers
    sim/
      __init__.py          Pluggable simulator registry (register_simulator, available_simulators, create_adapter)
      base.py              Simulator protocol (render, run, dataset, list_signals, check_supported), SimRequest, Rendered
      common.py            Shared adapter helpers (substitution, signal lookup, broadcast, log merge, npz waves)
      fake.py              FakeSimulator implementing Simulator (opt-in analytic stand-in)
      ngspice.py           ngspice adapter (.cir rendering, generic *.osdi discovery, .raw reader, Monte Carlo)
      vacask.py            VACASK adapter (native .sim + CADNIP lang=ngspice .cir rendering, acstb, .raw reader, oppoint, MC)
      spectre.py           Spectre adapter (mixed .scs/.cir rendering, configurable options/rawfmt, psfbin via psf-parser)
      psf/                 Spectre PSF helpers (pip psf-parser + ascii fallback)
    lib/                   Built-in measures (section 15)
    viewer/                Stubs for deferred averif view (M5)
  tests/
  examples/
    pdk/ihp_sg13g2/        Bundled IHP SG13G2 (tt/ss/ff/mc .scs Spectre, .cir ngspice, .sim VACASK)
    cmos_inverter/         Minimal Level-1 CMOS inverter timing demo
    vacask_native/         Pure native VACASK (.sim) RC AC + 2-pole acstb demo (no CADNIP, no PDK)
    ota_full_flow/         Self-contained Level-1 5T OTA full-flow reference
    ihp_ota_basic/         Multi-design 5T OTA (ota_5t / ota_5t_wide)
    ihp_comparator_adv/    Flat latched comparator (bisection, MC, recovery)
    ihp_pixel_fe/          Timepix3-style hybrid pixel front-end
```

### 5.2 User project layout

A project can use either a **flat layout** (single design) or a **multi-design
layout** (topology variants sharing one `spec.py`):

```text
# Flat single-block project (examples/ihp_comparator_adv/)
my_block/
  project.toml             Simulators, corners, license cap, store path
  design.toml              DUT path, [testbenches], [analyses], [roles], [parameters]
  dut/
    dut.cir                DUT subcircuit (or dut.scs)
  tb/
    latch.cir              Portable SPICE testbench
    recovery.cir           Additional SPICE testbench
    # stb.scs              Spectre-native testbench when needed (iprobe / stb)
  analyses/                Analysis templates only (.ac, .tran, stb, …)
  measures.py              Project @measure functions
  spec.py                  Project Spec and spec.check(...) definitions
  figures.py               Optional @figure and @analytic definitions
  schematic.py             Optional operating-point schematic drawing
  tests/                   Fast synthetic unit tests (pytest)
  store/                   invocations/waves + sim_index.jsonl (gitignored)
  reports/                 Published scorecards + assets/ (committed to git)

# Multi-design project (examples/ihp_ota_basic/: ota_5t + ota_5t_wide)
multi_block/
  project.toml
  spec.py
  measures.py              Optional; OTA uses averif.lib only
  designs/
    reference/
      design.toml          Optional based_on = "…"
    variant_a/
      design.toml
  dut/                     Shared or per-design netlists
  tb/                      Shared testbenches
  analyses/*
```

---

## 6. File formats

All configuration files use TOML (`tomllib` in Python 3.11+) validated with
**Pydantic v2** so errors report the exact file path and key. Numeric values
may use SI suffixes (`"100f"`, `"10m"`, `"1.2"`, `"20u"`), parsed by
`averif.units.parse_value`.

### 6.1 `project.toml`

```toml
[project]
name = "ihp_comparator_adv"

[simulator]
default = "spectre"             # "ngspice" | "vacask" | "spectre" | "fake"
setup = ""                      # Optional shell script sourced before simulator invocation
max_jobs = 16                   # Shared license cap (overridable via AVERIF_MAX_JOBS)
timeout = 600                   # Seconds per process; 0 disables averif's timeout
slots_dir = "~/.averif/slots"   # Cross-process flock directory

[simulator.ngspice]
binary = "ngspice"
num_threads = 1                 # OpenMP threads inside one ngspice (only emitted when set)
options = { reltol = "1e-4", abstol = "1e-12" }

[simulator.vacask]
binary = "vacask"
num_threads = 1                 # OpenMP threads (-n); only passed when set
blas_threads = 1                # OpenBLAS threads (-b); only passed when set
options = {}                    # Emitted as `options k=v` inside VACASK control

[simulator.spectre]
binary = "spectre"
options = { reltol = "1e-5", vabstol = "1e-8", iabstol = "1e-13" }
rawfmt = "psfbin"               # "psfbin" (default) | "psfascii" (fallback)
verilog_a = []                  # Explicit .va file list (emits ahdl_include lines automatically)

# Omit [corners] for a file-less corner named nominal (no model include).
[corners]
default = ["tt"]
files = { tt = "../pdk/ihp_sg13g2/tt.scs", ss = "../pdk/ihp_sg13g2/ss.scs",
          ff = "../pdk/ihp_sg13g2/ff.scs", mc = "../pdk/ihp_sg13g2/mc.scs" }

[corners.ngspice]
# Optional simulator-specific corner include overrides when running SPICE decks in ngspice
files = { tt = "../pdk/ihp_sg13g2/tt.cir", ss = "../pdk/ihp_sg13g2/ss.cir",
          ff = "../pdk/ihp_sg13g2/ff.cir" }

[corners.vacask]
# Optional VACASK-native (.sim) corner overrides
files = { tt = "../pdk/ihp_sg13g2/tt.sim", ss = "../pdk/ihp_sg13g2/ss.sim",
          ff = "../pdk/ihp_sg13g2/ff.sim", mc = "../pdk/ihp_sg13g2/mc.sim" }

[store]
path = "store"

[units]
# Reserved: project-defined derived units (parsed; unit registry wiring planned)
keV = { base = "C", factor = 4.3653e-17 }
```

### 6.2 `design.toml`

```toml
name = "latched_comparator"
description = "StrongARM dynamic latched comparator in IHP SG13G2"
netlist = "dut/dut.cir"         # .cir (SPICE), .sim (VACASK), or .scs (Spectre); path relative to design root
based_on = "reference"          # Optional baseline design name for `averif compare`
schematic = "schematic.py"      # Optional operating-point diagram renderer

[testbenches]
tb_latch    = "tb/latch.cir"    # Portable SPICE testbench
tb_recovery = "tb/recovery.cir" # Second SPICE testbench
# tb_stb    = "tb/stb.sim"      # VACASK-native testbench (auto-routes checks to vacask)
# tb_stb    = "tb/stb.scs"      # Spectre-native testbench (auto-routes checks to spectre)

[analyses]
# Maps analysis name -> testbench key (template file resolved in analyses/<name>.{cir,sim,scs})
tran_strobe   = "tb_latch"
tran_recovery = "tb_recovery"

[roles]
clock    = "clk"
input_p  = "inp"
input_n  = "inn"
output_p = "outp"
output_n = "outn"
vdd      = "vdd"
# Roles can also be lists: comparator = ["nout_cmp<0>", "nout_cmp<1>"]

[parameters]
# Complete dictionary of netlist parameters and defaults.
# Sweeping or overriding an undeclared parameter name is a plan-time error.
temperature = "27"
vdd         = "1.2"
vcm         = "0.6"
vos         = "0"
vos_sat     = "-0.5"
vos_small   = "0.01"
trise       = "20p"
cload       = "5f"

[sizing]
# Optional bounds metadata for sweeps or external optimizers
cload = { min = "1f", max = "20f" }

[settings]
# Optional non-netlist constants accessible via ctx.setting("...")
trim_bits = 6
```

### 6.3 Testbenches and analysis templates (identifier-only `{name}` templating)

- **Testbenches (`tb/*.cir` or `tb/*.scs`):** Standard standalone SPICE/Spectre
  files that instantiate `Xdut` and apply stimulus/loads. Designers can run them
  directly in `ngspice` or waveform GUIs without preprocessing. Flat examples
  keep them under `tb/`; table keys in `[testbenches]` stay stable (`tb_ac_op`,
  …) even when filenames drop the `tb_` prefix.
- **DUT (`dut/dut.cir`):** Device-under-test subcircuit, separate from stimulus.
- **Analysis files (`analyses/*.cir` or `analyses/*.scs`):** Short native
  analysis statements only (not stimulus). The same testbench can back multiple
  analyses (e.g. `dcop` and `ac` both map to `tb_ac_op`).

- **Identifier-only substitution rule:** When rendering a deck, `averif`:
  1. Emits `.param k=v ...` (SPICE) or `parameters k=v ...` (Spectre) at the
     top of the deck for all design parameters and overrides.
  2. Substitutes only clean identifier tokens matching
     `(?<!\$)\{([a-zA-Z_][a-zA-Z0-9_.]*)\}` (such as `{tstop}`, `{feedback_probe}`, or
     `{files.pwl_in}`). A leading `$` marks an RNL template (`${name}`) and is left as written.
  3. Leaves SPICE inline math expressions containing operators or spaces (such
     as `{vcm + vos/2}`) completely untouched for the simulator to evaluate.
  4. Raises a plan-time error if any `{identifier}` token is unresolved.

---

## 7. Python verification API

### 7.1 `spec.py` (Requirements, limits, sweeps, Monte Carlo)

`spec.py` is pure Python. Every `spec.check(...)` binds directly to a Python
measure function (`measures.py` or `averif.lib`), eliminating string-matching
errors and enabling IDE navigation and static validation.

```python
from averif import MonteCarlo, Spec, gt, in_range, lib, lt
from measures import input_offset, overdrive_recovery, prop_delay

spec = Spec("IHP SG13G2 Dynamic Latched Comparator")

O1 = spec.check(
    id="O1",
    text="Input offset voltage spread < 5 mV (1 sigma)",
    measure=input_offset,
    limit=lt("5 mV"),
    mc=MonteCarlo(samples=100, chunk=25, stat="std", cpk=True, ci=0.95),
    corners=["mc"],
)

C1 = spec.check(
    id="C1",
    text="Propagation delay < 100 ps across overdrive and PVT",
    measure=prop_delay,
    limit=lt("100 ps"),
    over={"overdrive": ["10m", "20m", "50m"]},
    corners=["tt", "ss", "ff"],
    requires=[O1],
)

R1 = spec.check(
    id="R1",
    text="Overdrive recovery time < 150 ps from 500 mV saturation",
    measure=overdrive_recovery,
    limit=lt("150 ps"),
    fixed={"sat_overdrive": "500m", "small_overdrive": "10m"},
    corners=["tt", "ss"],
    requires=[O1],
)
```

`spec.check(...)` fields:
- `id`: Unique requirement identifier (`"O1"`, `"C1"`, `"S1"`).
- `text`: Human-readable requirement string shown in scorecards and viewer.
- `measure`: Callable decorated with `@measure(...)` (from `measures.py` or
  `averif.lib`).
- `args`: Optional dictionary of static arguments passed to `measure` (e.g.
  `{"out": "role:output"}` for `lib.dc_gain`).
- `limit`: `gt("40 dB")`, `ge("60 deg")`, `lt("100 ps")`, `le("5 mV")`,
  `in_range("0.9 V", "1.1 V")`, or `None` (only when `informative=True`).
  Units are checked for dimensional compatibility with `@measure(unit=...)` at
  plan time.
- `over`: Dict of condition axes (`{param_or_arg: [values...]}`). Evaluated as a
  Cartesian product.
- `points`: Optional list of explicit condition dicts (`[{"a": 1, "b": 2}, ...]`)
  added to `over` when axes co-vary.
- `fixed`: Dict of constant condition overrides held across all points.
- `corners`: List of corner names (defaults to `project.toml [corners].default`,
  or `nominal` with no include when `[corners]` is omitted).
- `worst`: Aggregation operator over conditions (`"min"`, `"max"`, `"maxabs"`,
  `"all"`). Inferred automatically from `limit` direction when omitted
  (`gt`/`ge` → `"min"`, `lt`/`le` → `"max"`, `in_range` → `"all"`).
- `mc`: Optional `MonteCarlo(samples, chunk=25, stat="std", at=None, cpk=False,
  ci=0.95, variations="mismatch")`. `stat` is one of `"std"`, `"mean"`,
  `"min"`, `"max"`, `"mean+3std"`. `variations` is `"mismatch"` | `"process"`
  | `"all"` (Spectre `montecarlo variations=`). ngspice supports `"mismatch"`
  only. On Spectre, non-bisect MC checks batch draws in `chunk`-sized
  `numruns` chunks (bisection stays `numruns=1`). (`at` and `cpk` are reserved
  on the dataclass and tracked in [`roadmap.md`](roadmap.md).)
- `requires`: List of companion `Check` objects (or IDs). If a required check
  fails or is not evaluated, this check is marked `"not_usable"`.
- `status`: `"confirmed"` (default) or `"proposed"`.
- `informative`: `bool` (default `False`; informative checks are reported but
  do not fail the scorecard verdict). Without a limit they get status `INFO`.
- `plot`: `bool` (default `True`; `plot=False` suppresses scorecard figures
  for this check).
- `tags`: Optional list of string labels used to select check subsets at plan
  time (for example `["smoke", "opt", "signoff"]`). Tags name **intent**, not
  alternate limits: the same check keeps the same limit whether run under
  `opt` or `signoff`. If an optimizer needs a cheaper proxy, declare a separate
  check (e.g. `S1_fast`) and tag that `opt` — do not silently weaken the real
  requirement. Selection composes with `--only` (IDs remain the precise
  override). `requires` still applies: selecting a dependent check pulls or
  honestly marks upstream needs. CLI:
  `averif run <design> --tags smoke,opt` and/or
  `averif run <design> --profile opt`, with the chosen filter recorded in
  `plan.json` / `scorecard.yaml` so a cheap PASS is never confused with
  signoff. Built-in profiles (filters, not hard enums): `smoke` → `{smoke}`,
  `opt` → `{smoke,opt}`, `signoff` → all checks.

### 7.2 `measures.py` (`@measure`, `Context`, `Run`, `Wave`, `marks`)

Every custom measurement is a single linear Python function taking `ctx: Context`
followed by any swept/fixed keyword parameters:

```python
from averif import Context, invalid, measure


@measure(unit="V")
def input_offset(ctx: Context) -> float:
    """Input-referred offset voltage $V_{os}$ found by bisection on decision polarity."""
    vdd = ctx.param("vdd")

    def trips_high(vos_trial: float) -> bool:
        run = ctx.sim(
            "tran_strobe",
            params={"vos": vos_trial, "tstop": "1.2n"},
            save=["role:output_p"],
        )
        return run.wave("role:output_p").value_at(t="1.15n") > vdd / 2

    return ctx.bisect(trips_high, lo="-20m", hi="20m", tol="0.1m")


@measure(unit="s")
def prop_delay(ctx: Context, overdrive: float = 10e-3) -> float:
    """Clock-to-output propagation delay $t_{pd}$ at overdrive above $V_{os}$."""
    vos = ctx.need(input_offset)
    vdd = ctx.param("vdd")

    run = ctx.sim(
        "tran_strobe",
        params={"vos": vos + overdrive, "tstop": "1.5n"},
        save=["role:clock", "role:output_p", "role:output_n"],
    )

    clk = run.wave("role:clock")
    vdiff = run.wave("role:output_p") - run.wave("role:output_n")

    t_clk = clk.crossing(vdd / 2, edge="rising")
    t_out = vdiff.crossing(vdd / 2, edge="rising", after=t_clk)
    if t_clk is None or t_out is None:
        return invalid("comparator failed to latch after rising clock edge")

    run.mark_span(t_clk, t_out, label=f"t_pd = {(t_out - t_clk) * 1e12:.1f} ps")
    return t_out - t_clk
```

`Context` methods:
- `ctx.param(name) -> float`: Returns the resolved numeric parameter value for
  the current condition (handling SI suffixes).
- `ctx.setting(name) -> Any`: Reads a value from `design.toml [settings]`.
- `ctx.need(measure_fn, **overrides) -> float`: Declares a dependency on
  another measure at the current corner/fixed condition (merged with
  `overrides`). Returns the resolved numeric value (or a `NeedProxy` during
  dry-run planning). If the dependency is `invalid` or `not_evaluated`, the
  dependent evaluation aborts cleanly as `not_evaluated`.
- `ctx.sim(analysis, params=None, save=(), tb=None, extra=(), files=None) -> Run`:
  Runs (or retrieves from cache) a simulation using the testbench mapped to
  `analysis` in `design.toml [analyses]` (or explicit `tb=...`). `save` must
  list the roles/nets the measure will `run.wave(...)` (selective default);
  `save=["*"]` opts into saving every signal. `extra` and `files` are reserved
  and currently raise `PlanError` if passed.
- `ctx.bisect(predicate, lo, hi, tol, max_iter=30) -> float`: Adaptive
  bisection search over `[lo, hi]` until `hi - lo <= tol`. Returns `invalid` if
  endpoints do not bracket a transition.

`Run` and `Wave` methods:
- `run.wave(signal_or_role, analysis=None) -> Wave`: Loads a waveform (`"role:output_p"` or raw node name). Raises an error if the signal was not listed in `save=[...]`.
- *(Planned — see [`roadmap.md`](roadmap.md)):* `run.oppoint() -> OpPoint` for DC operating-point device regions (`gm/Id`, `Vdsat`, SOA) and `run.table(name)` for simulator-computed tables.
- `run.mark_hline(y, label, on=..., style="measured")`, `run.mark_vline(x, label, on=..., style="measured")`, `run.mark_span(x0, x1, label, on=..., style="measured")`, `run.mark_point(x, y, label, on=..., style="measured")`: Attaches plot evidence stored in `meta.json` and `results.parquet`.
- `Wave` supports `+`, `-`, `*`, `/` with scalars or other `Wave` objects (interpolating onto a common grid if needed), `.value_at(t=...)`, `.crossing(level, edge="rising"|"falling", after=None, before=None, occurrence=1)`, `.crossings(...)`, `.peak()`, `.min(after=, before=)`, `.max(after=, before=)`, `.x_at_min(...)`, `.x_at_max(...)`, `.integral()` (trapezoidal), `**`, unary `-`, `abs()`, `.rms()`, `.db20()`, and `.phase_deg()`. All of them are trace-safe.

### 7.3 Measure-attached figures & analytics

Plots belong with the measure. Register post-aggregation charts on the
`@measure` function (co-located in `measures.py`). They run after all
conditions finish, receiving the check’s `ok` rows from `results.parquet`
(`cond.*` also exposed without the prefix, e.g. `corner`, `overdrive`):

```python
import matplotlib.pyplot as plt
import pandas as pd
from averif import Context, measure


@measure(unit="s")
def prop_delay(ctx: Context, overdrive: float = 10e-3) -> float:
    ...


@prop_delay.figure(caption="Propagation delay vs. overdrive across PVT corners")
def _(df: pd.DataFrame, limit):
    fig, ax = plt.subplots(figsize=(6, 3.5))
    for corner, grp in df.groupby("corner"):
        grp = grp.sort_values("overdrive")
        ax.plot(grp["overdrive"] * 1e3, grp["value"] * 1e12, marker="o", label=str(corner))
    if limit is not None:
        ax.axhline(limit.value * 1e12, color="crimson", linestyle="--", label=f"Limit ({limit.display()})")
    ax.set_xlabel("Input Overdrive (mV)")
    ax.set_ylabel("Propagation Delay (ps)")
    ax.grid(True, alpha=0.3)
    ax.legend()
    return fig


@prop_delay.analytic(title="Corner Sensitivity Summary")
def _(df: pd.DataFrame) -> pd.DataFrame:
    ...
```

PNGs land in `assets/<ID>_<slug>.png` and are embedded in `scorecard.md`.
A figure function may accept a third argument `ctx: FigureContext` to load
cached waveforms for any row via `ctx.waves_for(row, index=0)` or
`ctx.load_waves(sim_hash)` (with `ctx.sims_for(row)` unpacking the `sims`
column). `matplotlib` is a core dependency. If that import fails, figures are
skipped with a warning.

### 7.4 Schematics (RNL live; schemdraw OP optional)

**RNL (live):** If the DUT netlist carries RNL 0.4 records and `rnl` is on
`PATH`, `averif` runs `rnl render` and embeds every drawable sheet at the top
of `scorecard.md` (`assets/schematic.svg`, or `assets/schematic_<cell>.svg`
when several cells are drawn). Empty “(nothing is drawn)” sheets are skipped.
Missing `rnl` warns and skips — it does not fail the run. Virtuoso/xschem
remain the authoring source of truth.

**`schematic.py` OpPoint (still open):** When `schematic = "schematic.py"` is
set in `design.toml`, a future path may run a nominal `dcop` and invoke
`draw(op: OpPoint, params: …)` via `schemdraw` / `lcapy` into
`assets/schematic_op.png`. Not required when RNL is present.

---

## 8. Planner and trace-mode execution

Because `measures.py` functions are written linearly with `ctx.need(...)`,
`ctx.sim(...)`, and `ctx.bisect(...)`, `averif plan` builds the full DAG
without launching any simulator by running each measure once in **trace mode**:

1. **Validate & expand conditions:** Validate `spec.py` limits/units and
   parameter/argument names against `design.toml` and measure signatures. Expand
   `over` Cartesian products, `points`, `fixed`, `corners`, and `MonteCarlo`
   samples/chunks.
2. **Trace `Context`:** For each `(measure, condition)`:
   - `ctx.need(dep_fn, **kw)` records a `NeedEdge` and returns a symbolic
     `NeedProxy(dep_fn, cond)` that supports standard Python math (`vos + 0.01`,
     `vos - 0.5`) by building lightweight expression trees resolved once `dep_fn`
     completes.
   - `ctx.sim(analysis, params, save, ...)` validates that `analysis` exists,
     all `params` exist in `design.toml [parameters]`, and all `save` entries
     resolve to valid roles/signals. It records a `SimNode` (with any
     `NeedProxy` parameter expressions) and returns a `TraceRun` whose `Wave`
     methods return neutral symbolic values so the measure function runs to
     completion without raising.
   - `ctx.bisect(pred, lo, hi, tol)` records a `SearchNode` and invokes `pred`
     once with a symbolic trial value to capture the trial `SimRequest` template.
3. **Deduplicate & check cache:** Identical `(measure, normalized_condition)`
   nodes and identical rendered simulation hashes are merged. Runs whose
   `sim_hash` resolves via `store/sim_index.jsonl` to an existing
   `waves/.../raw/` directory are marked `cached`.
4. **Emit plan files:** Writes `plan.json` and deterministic `plan.md` into the
   invocation directory. When another check in `spec.py` sweeps a parameter
   that every check in this plan holds at one value, `plan.md` names that
   axis (for example `` `factor` fixed at 1; other checks cover 0.8, 1.2 ``).
   `averif plan` exits here; `averif run` hands the DAG to the executor.

---

## 9. Executor and license slots

- **In-process DAG scheduler (`executor/scheduler.py`):** Runs nodes as soon as
  upstream dependencies finish, prioritizing `SearchNode` bisection steps so
  dependent sweeps unblock quickly.
- **Monte Carlo bisection pinning:** When a `MonteCarlo(samples=N)` check calls
  `ctx.bisect(...)`, the planner expands `N` independent `SearchNode`s (`mc_index = 1..N`). Every trial simulation inside sample `i` passes `(seed, mc_first=i, mc_runs=1)` to the simulator adapter so all bisection trials for sample `i` evaluate the exact same random mismatch realization (`MonteCarlo.seed` defaults to 42; `seed=None` leaves the simulator RNG to itself). Non-adaptive MC measures run in batch chunks (`mc_first`, `mc_runs=chunk`).
- **Cross-process license slots (`executor/slots.py`):** Acquires one of
  `max_jobs` lock files (`slot-00.lock` .. `slot-NN.lock`) in `slots_dir` using
  `fcntl.flock` before launching a simulator subprocess and releases it on exit.
- **Optional Spectre admission check (`executor/license.py`):** After cache
  lookup and duplicate suppression, the slot holder runs `[simulator.spectre].license_check`
  before `started`. Exit 0 permits launch; 1 releases the slot and retries with
  jitter; other exits fail the job. `license_check_timeout` (default 1800 s)
  covers probes, backoff and slot reacquisition from the first probe onward.
  The first busy response emits `waiting_license`. `license_wait_s` tracks
  probes and backoff separately from `slot_wait_s` and `simulator_s`.
  This check does not reserve a license or replace Spectre's native queue.
- **Process timeout:** ngspice uses `[simulator].timeout` (default 600 seconds).
  Spectre adds `AVERIF_SPECTRE_LICENSE_WAIT` (default 1800 seconds) to a
  nonzero timeout. Zero disables the process deadline, not `+lqtimeout`.
- **Failure & interrupt policy:** A simulator error marks that `SimNode` failed
  with extracted `ERROR` lines from `sim.log`, propagating `"not_evaluated"` to
  dependents while allowing unrelated checks to finish. `Ctrl-C` stops new
  dispatches, waits for active runs, and writes partial results and scorecards.
- **Progress events (`events.jsonl`):** Appends structured JSON events
  (`invocation_started` / `invocation_finished`, `queued`, `node_started` /
  `node_finished`, `waiting_slot`, `started`, `finished`, `failed`, `cached`).
  Sim `finished` / `failed` carry `duration_s`, `slot_wait_s`, and
  `simulator_s`; node and invocation finish events carry `duration_s`.
- **Timing summary (`timing.md`):** Human-readable wall clock plus slowest sims
  and check nodes, derived from `events.jsonl` at finalize. Scorecard
  `provenance.wall_s` mirrors the invocation wall clock.
- **Live progress snapshot:** Overwrites `progress.txt` / `progress.json` with
  nodes done/total, cumulative `slot_wait_s`, sims started/finished/cached/failed/running, and
  slots_in_use/max_jobs. The stderr one-liner puts `slot_wait` next to the node
  count. Disable with `AVERIF_PROGRESS=0`. Agents read `progress.txt` or `averif status`.

---

## 10. Cache and result store

### 10.1 Content-addressed hashing (`store/hashing.py`)

Each concrete simulation is hashed with SHA-256 over:
- Rendered top netlist text (`top.cir` or `top.scs`),
- Content hashes of every recursively included file (DUT, testbench, analysis,
  PDK corner/model files, Verilog-A sources, `files` attachments), cached by
  `(path, size, mtime)` in `store/hashes.json`,
- Simulator name, simulator version string, and adapter `version_tag`.

### 10.2 Directory layout

```text
store/
  sim_index.jsonl               append-only {"hash": sim_hash, "path": "invocations/.../waves/<check>/<leaf>"} lines
  invocations/<YYYYMMDD-HHMM>_<design>_<kind>/
    plan.json                   Machine-readable execution DAG
    plan.md                     Deterministic Markdown verification plan
    events.jsonl                Timestamped scheduler event log (with duration_s fields)
    timing.md                   Wall clock + slowest sims/nodes (debug)
    progress.txt                Live human/agent progress snapshot (overwrite)
    progress.json               Same fields as JSON for tooling
    results.parquet             Canonical per-condition / per-sample measurement table
    scorecard.yaml              Canonical structured scorecard (read by scripts & AI agents)
    scorecard.md                Deterministic Markdown report (read by humans in Cursor/Git)
    devices.md                  MOS rows from the substituted design netlist
    assets/                     Deterministic PNG charts & optional schematic_op.png
    waves/                      Single tree: sims run here (see below)
  ahdlcmi/                      Spectre Verilog-A compile cache
  hashes.json                   Input file hash cache
```

**Single sim tree** (`invocations/.../waves/`):

```text
waves/
  O1/
    mc001__vos_-0.15__tran_strobe/   # Spectre/ngspice work dir (no symlink, no mirror)
      top.scs | top.cir
      sim.log
      meta.json
      inputs.json
      raw/
      .sim_hash
  C1/
    ss__overdrive_0.01__tran_strobe/
  _need/                             # ctx.need / empty check_id
    tt__ac_op/
```

- One copy of netlist / log / waveforms: under `waves/<check>/<leaf>/`.
  Leaf = `{corner}[__mcNNN][__axis_value…]__{analysis}`; collisions append
  `__<hash8>`. Failed sims leave the same folder for log review.
- `sim_index.jsonl` is the sole hash→path index for cache hits, figures,
  `check --from`, and `averif cache gc` (which deletes `raw/` via that index).
  Each new run appends one line with `O_APPEND`, so concurrent invocations on
  the same store never rewrite each other's entries; the last line for a hash
  wins, and a lookup miss rereads lines other processes appended.
- `FakeSimulator` follows the same `RunStore` contract as real simulators,
  writing `waves/<check>/<leaf>/raw/waves.npz` and `meta.json` indexed in
  `sim_index.jsonl`.
- Engine resolves by `sim_hash` → `sim_index.jsonl` → `adapter.dataset(raw_dir)`.
  Missing `raw/` after GC is an honest miss.

### 10.3 `results.parquet` schema

One row per `(check, measure, condition, design, invocation)`. Checks with
identical measure inputs share one evaluation, but each gets its own row for
grading. Repeated `ctx.need` calls for those inputs share one row with `check=""`.

| Column | Type | Meaning |
| :--- | :--- | :--- |
| `invocation` | `str` | Invocation directory name |
| `design`, `design_hash` | `str` | Design name and hash of its files |
| `check` | `str` | Check ID (`"C1"`, `"O1"`), or `""` for internal `ctx.need` measures |
| `measure`, `measure_hash` | `str` | Measure name and SHA-256 of `measures.py` |
| `cond.*` | `mixed` | One column per condition axis (`cond.corner`, `cond.overdrive`, `cond.mc`, ...) |
| `value` | `float64` | Numeric value in the measure's declared base unit |
| `unit` | `str` | Declared measure unit (`"V"`, `"s"`, `"dB"`, `"deg"`, `"A"`) |
| `status` | `str` | `"ok"`, `"invalid"`, or `"not_evaluated"` |
| `reason` | `str` | Failure or invalidity explanation |
| `sims` | `list[str]` | Run hashes used to compute this row, including a simulation that failed while computing it |
| `marks` | `str` (JSON) | Serialized waveform marks attached during measurement |
| `git_commit`, `git_dirty` | `str`, `bool` | Repository provenance |
| `created` | `timestamp` | UTC creation timestamp |

### 10.4 Waveform storage & simulator-side measurement exception

- Keep native simulator outputs (`psfbin` for Spectre, `.raw` for ngspice) in
  `invocations/.../waves/<check>/<leaf>/raw/` without converting to `.npz`
  or HDF5. Do not dual-write Spectre/ngspice waves as invocation `.npz`
  archives or a second `sims/` payload tree.
- Figures and `check --from` load via content-addressed `sim_hash` →
  `sim_index.jsonl` → that waves directory (Section 10.2).
- **Selective by default:** Save only signals listed in `ctx.sim(...,
  save=[...])` (unioned across measures sharing a simulation). Adapters emit
  Spectre `saveOptions save=selected` + `save …` (automatically escaping `<`/`>`
  bus delimiters), or ngspice `.save …` — never dump every node unless asked.
  Empty `save` is an error (do not fall back to “all”). Opt-in full dumps:
  `save=["allpub"]` → Spectre `save=allpub` (public schematic nets, skipping
  internal device pins; full save fallback on ngspice/fake); `save=["*"]` or
  `"all"` → Spectre `save=all` / ngspice `.save all`.
- **Exception (measuring inside the simulator):** For huge transient Monte
  Carlo runs where saving family waveforms would exceed disk limits, analysis
  templates may use `.measure` statements or Verilog-A event monitors read via
  `run.table(...)`, provided a Python waveform measure cross-checks the first
  chunk within tolerance.

---

## 11. Checks, aggregation and status

1. **Per-point status:** `"ok"`, `"invalid"` (measure returned `invalid(...)`
   or raised), or `"not_evaluated"` (simulation failed or upstream `ctx.need`
   was not `"ok"`).
2. **Aggregation:** Aggregate `"ok"` rows using `worst` (`min`, `max`, `maxabs`,
   `all`) over `over`/`points`/`corners`, or the `MonteCarlo` statistic (`std`,
   `mean`, `min`, `max`, `mean+3std`; other names raise at plan time), plus
   a bootstrap `ci` on σ. `fail_fraction`, `yield` and `cpk` are planned.
3. **Check status:**
   - `"PASS"` / `"FAIL"` when all required conditions are `"ok"`, with signed
     relative margin `%` (`+` = passing, `-` = failing).
   - `"NOT_EVALUATED"` if any required condition is not `"ok"` (unless
     `allow_partial=True`).
   - `"NOT_USABLE"` if any check listed in `requires=[...]` did not `"PASS"`.
   - `"STALE"` flag in viewer/CLI if `design_hash` or `measure_hash` changed
     since the invocation ran.
4. **Failure detail:** Each check summary records `n_points`, `n_bad`, and one
   short `reason` (the most common error line, absolute paths reduced to the
   filename). The run prints `C1 NOT_EVALUATED 17/120 spectre: ERROR ...`.
   `averif why <check>` lists the failing conditions, each distinct reason
   once, and a path to `sim.log`.
5. **Scorecard verdict & exit codes:**
   - `PASS` (exit code `0`): Every non-informative check passed (and at least one graded check exists).
   - `INFO` (exit code `0`): All checks are informative (no graded checks) and none failed evaluation.
   - `FAIL` (exit code `1`): At least one non-informative check failed.
   - `INCOMPLETE` (exit code `2`): Zero failures, but one or more checks are
     `NOT_EVALUATED` or `NOT_USABLE`.
   - Exit code `3`: Configuration, validation, or CLI usage error.

---

## 12. Deterministic reports, plots and interactive viewer

### 12.1 Deterministic `scorecard.md` (`averif/report.py`)

Generated automatically at the end of `averif run`, `averif check`, or
`averif report <invocation>` using pure Python (no LLM calls):
1. **Header:** Design name, netlist hash, verdict, git commit/dirty status,
   simulator version(s), and status counts.
2. **Simulation Parameters table:** Full effective parameter set merging
   `design.toml [parameters]`, `--set` overrides, and swept axes.
3. **Operating-Point Schematic (optional):** If `schematic.py` is configured
   and `dcop` ran, renders `assets/schematic_op.png` and embeds it.
4. **Overview table:** All checks sorted by margin (failures first) with
   status, ID, requirement text, the reported number, limit, margin `%`, and
   worst condition. Limited checks name that number **Worst** (the worst point
   against the limit). Informative checks use a separate table whose number is
   **Extreme**. `devices.md` beside the scorecard lists MOS instances from the
   design netlist after `{name}` substitution (`w`, `l`, `m`, `mf`, `ad`,
   `as`, `pd`, `ps`). `averif report` regenerates it.
5. **Failing & Attention Items + Figures:** Detailed breakdown of failing/not-evaluated
   checks, resolved `ctx.need(...)` values, run hashes, default or `@figure`
   charts (`assets/<ID>_*.png`), worst-case waveform plots with `marks`
   overlaid, and `@analytic` summary tables.

### 12.2 Local interactive viewer (`averif view`) — deferred

Not in the current CLI. Plan: [`roadmap.md`](roadmap.md).

- Bind `127.0.0.1`, ephemeral port, random `?token=` URL.
- FastAPI + vendored **uPlot** (ViVA-inspired); no CDN. Tabs: **Scorecard**
  (default) | **Waves** | later **Schematic** (RNL / OP PNG) in one viewer.
- Read-only from `scorecard.yaml`, `results.parquet`, `plan.json`, and
  invocation `waves/` / `raw/`. Server-side zoom decimation and a safe NumPy
  expression bar. Measure `marks` on waveforms.

---

## 13. Command line & Python API

```text
averif init <name> [--template rc|ota]                      Copy a starter project that runs on ngspice with no PDK
averif doctor                                               One line per tool and the command that fixes a gap
averif list [designs|checks|measures|analyses|testbenches|labels]
averif plan [<design>] [--only C1,O1] [--tags smoke,opt] [--profile opt] [--corner ss] [--set k=v]
averif run [<design>] [same options] [--sim fake|ngspice|vacask|spectre] [--as LABEL] [--force]
averif sweep [<design>] --vary p=a:b:n [--only C1] [--tags opt] [--profile opt] [--sim …] [--as LABEL] [--force]
averif check --from <invocation|label>                      Recompute measures from cached waveforms
averif report <invocation|label>                            Regenerate scorecard.md, assets/, devices.md
averif keep --as <label> [<invocation|label>] [--force]     Pin a run (default: latest); renames dir to `…__<label>`
averif publish <invocation|label> [reports/]                Copy scorecard.md + assets/ to git reports dir
averif status [<invocation|label>]                          Print progress.txt (default: latest)
averif why <check> [<invocation|label>]                     Failing conditions, short reason, sim log (default: latest)
averif waves <check> [<invocation|label>] [--corner c] [--mc N] [--raw] [--json]  Resolve work dirs and raw/PSF paths (incl. cache hits)
averif sim [<design>] --analysis <name> [--corner ss] [--set k=v] [--save net,role:out] [--mc N] [--sim ngspice]
averif compare <a> <b> [c ...]                              Diff two or more scorecards; writes compare.md under last
averif cache gc [--keep-days 30]                            Prune unreferenced waves/*/raw/ and *.ahdlSimDB/
```

`<design>` may be omitted when the project has one design. `--sim` defaults
to `project.toml` `[simulator].default`. Override concurrency via
`AVERIF_MAX_JOBS` (or `[simulator].max_jobs` in `project.toml`).

### 13.1 Ad-hoc simulation (`averif sim`)

Checks are the normal path. To render one analysis with the same deck the
executor would run, without a measure:

```text
averif sim [<design>] --analysis dcop [--corner ss] [--set b0=1.2] [--save role:csa_out]
```

`--corner` defaults to the first `[corners].default` entry. `--save` defaults
to `[simulation] save` in `project.toml` when that list is set, and otherwise
to every node (`*`). Keeping every node is the slow path on a segmented bus.
`--set` names must already be `[parameters]` in `design.toml`; an unknown name
says to add it there and does not dump the whole parameter list. `--mc` is one
sample index (`numruns=1 firstrun=<mc>`), not a sample count. A one-point
analysis prints the operating point; a transient or sweep prints a short
per-signal summary. The deck, log, and `raw/` land under
`store/invocations/<stamp>_<design>_sim/`. The same deck again is a cache hit
(`store/sim_index.jsonl`) and prints the earlier directory. Two `simulate`
calls in the same second get distinct directories.

### 13.2 High-level Python API (`averif.api`)

Top-level functions re-exported from `averif` allow scripts, test harnesses,
and external optimizers to drive verification without CLI subprocesses:

```python
import averif

plan = averif.plan("ota_5t", root=".", only=["P1"], corner="tt")
run_res = averif.run("ota_5t", root=".", profile="smoke", simulator="ngspice")
sweep_res = averif.sweep("ota_5t", root=".", varies=["ibias=10u:30u:3"], profile="opt")

result = averif.simulate("dcop", design="pixel_fe", corner="tt", params={"b0": 1.2})
result.op["v(csa_out)"]          # one sample → volts
result.work_dir                  # deck, sim.log, raw/

edge = averif.simulate("tran_strobe", design="latched_comparator", save=["role:output_p"])
edge.waves["role:output_p"].crossing(0.6, edge="rising")
```

`averif.run()` and `averif.sweep()` return a `RunResult(invocation, exit_code,
verdict, scorecard)`. `averif.simulate()` does not retarget `latest`, does not
plan checks, and does not write a scorecard. A `.scs` bench under
`--sim ngspice` raises `PlanError` in `simulate` (a check run records
`NOT_EVALUATED`).

Deferred (not in CLI yet): `averif view` (M5), `averif test` (use `pytest`
directly).

**Iteration workflow:** each successful `run` retargets labels `latest` and
`current`. A name passed to `--as` or `keep --as` is written once: if that
label already points at another invocation, the command stops unless
`--force` is passed. `averif list labels` prints each label's invocation,
the filter stored on its scorecard, and `design_hash`. While optimizing, keep
iterating; when a result looks interesting, `averif keep --as v3`, then later
`averif compare v3 latest`. Keep also
renames the invocation directory to `<original>__v3` (label postfix) so
`ls` still sorts by run time. Optional `averif publish v3`
copies the scorecard into git-tracked `reports/`. Labels live under
`store/labels/<name>.json`. The full designer loop (smoke → initial spec →
verify → sweep/opt with limited checks → signoff → topology change) is
documented in [`typical_workflow.md`](typical_workflow.md).

---

## 14. Simulator adapters

All adapters implement the `Simulator` protocol (`name`, `version_tag`,
`version()`, `check_supported()`, `render()`, `run()`, `list_signals()`,
`dataset()`) in `src/averif/sim/` and are instantiated through the pluggable
registry in `src/averif/sim/__init__.py` (`register_simulator`,
`available_simulators`, `create_adapter`). Shared substitution, signal lookup,
log merging, subprocess execution (`executor/local.py`), and `.npz` wave
persistence live in `src/averif/sim/common.py`.

### 14.1 `fake` (`src/averif/sim/fake.py`)

Analytic behavioral stand-in for fast, license-free testing of the planner,
executor, caching, and checks. It does not read the netlist: it produces
deterministic waveforms and operating points from `vdd`, `vos`, `overdrive`,
`cload`, `ibias`, and `temperature`, with simulated corner shifts and seeded
Monte Carlo Gaussian offsets. A project opts in with `[simulator.fake] model =
"ota"` or `"comparator"`; any other project stops before a simulation. The
verdict prints as `PASS (fake engine, synthetic data)` and `scorecard.yaml`
sets `provenance.synthetic: true`.

### 14.2 `ngspice` (`src/averif/sim/ngspice.py`)

- **Default engine for portable SPICE decks (`*.cir`):** Renders a top-level
  SPICE deck including PDK models, DUT subcircuit, `.param` overrides,
  testbench `.cir`, analysis `.cir`, `.save` list, and batch `write` commands
  for binary `.raw` output.
- **Waveform reader:** Reads ngspice `.raw` files into `Dataset` / `Wave`
  objects with a lightweight built-in NumPy `.raw` parser (no `spicelib`).
- **Noise:** A `.noise` analysis template writes the `noise1` spectra plot
  (`onoise_spectrum`, `inoise_spectrum`) instead of the `.save` vectors.
- **OSDI & options:** Automatically discovers all `*.osdi` files next to the
  PDK corner (or in `AVERIF_OSDI_DIR`) and emits `pre_osdi` commands. Emits
  `.option k=v` from `[simulator.ngspice].options` in `project.toml`.
- **Threads:** Only when `[simulator.ngspice].num_threads` is set does each
  ngspice run `set num_threads=N` with `OMP_NUM_THREADS` and
  `OMP_THREAD_LIMIT` set to the same `N`. Unset, ngspice's own default (8)
  applies untouched. Parallelism across simulations comes from `max_jobs`.
- **Monte Carlo seed:** `.option seed=<MonteCarlo.seed + sample>` pins
  `agauss()` draws to per-sample realizations (including `mc_first=i,
  mc_runs=1` for bisection pinning; without a seed line every one-process-per-
  sample run would draw the same first value). The seed is a visible
  `MonteCarlo` API default (42) the user can override or disable with
  `seed=None` to leave the simulator RNG untouched.
- **Aborted transients:** ngspice can abort a transient mid-analysis
  (`Timestep too small`, `run simulation(s) aborted`) yet exit 0 with a
  truncated `.raw`. Log markers classify such runs as failed — never as a
  clean "no event" waveform — and the check ends `NOT_EVALUATED`. averif
  runs the deck exactly once, as rendered: it never rewrites simulation
  parameters (integration method, gmin, tolerances). Convergence choices
  belong to the user, in their analysis deck or `[simulator.ngspice].options`.
- **Routing:** `averif plan` labels `.cir` benches with `[simulator].default`
  and `.scs` benches (such as `stb.scs`) with `spectre`. A run uses the
  `--sim` engine for every check it evaluates. Under `--sim ngspice`, a
  `.scs` check stays `not_evaluated`. The scorecard **Simulator** column
  records that engine, not the plan label.

### 14.3 `spectre` (`src/averif/sim/spectre.py`)

- **Mixed-language rendering:** Combines native Spectre PDK/DUT/analysis
  blocks (`simulator lang=spectre`) with SPICE testbenches (`simulator
  lang=spice`) in a single `top.scs` deck:
  ```spectre
  simulator lang=spectre
  global 0
  include "/path/to/pdk/ss.scs"
  include "/path/to/dut.cir"

  simulator lang=spice
  .param temperature=27 vdd=1.2 vos=0.01185
  .include "/path/to/tb_latch.cir"
  .tran 1p 1.5n

  simulator lang=spectre
  simulatorOptions options temp=27 reltol=1e-5 vabstol=1e-8 iabstol=1e-13 rawfmt=psfbin
  saveOptions options save=selected
  save clk outp outn
  ```
- **Portable analysis templates:** A `.cir` analysis file is translated into
  Spectre statements: `.option(s) k=v`, `.op`, `.tran step stop [start
  [maxstep]]`, `.ac dec n f1 f2`, `.dc src start stop step` (source sweep),
  and `.noise v(p[,n]) src dec n f1 f2` (output noise referred to `src`, read
  back as the `onoise_spectrum` wave like ngspice). Options stay outside the
  `montecarlo` block.
- **Binary PSF output:** Passes `-format psfbin` and `rawfmt=psfbin`; reads
  waveforms via the `psf-parser` dependency (`averif.sim.psf.read_psf`) with
  a lightweight `psfascii` fallback.
- **Spectre extensions:** Supports `stb` (always isolated in its own request
  because `iprobe` modifies loop loading), `montecarlo` (`numruns`, `firstrun`,
  `seed` from `MonteCarlo.seed`, `variations=mismatch`), and shared
  `ahdl/` Verilog-A compilation cache. The `simulatorOptions` statement carries
  only user-configured `[simulator.spectre].options`, an explicitly supplied
  temperature, and the `rawfmt` output plumbing Spectre requires for PSF capture;
  the generated DC operating point carries no homotopy aids, and analyses without
  a user template are not invented — Spectre defaults apply wherever the user
  supplied nothing.

### 14.4 `vacask` (`src/averif/sim/vacask.py`)

- **Native `.sim` and portable `.cir` rendering:** Native `.sim` testbenches
  and analyses render directly into `top.sim` (and auto-route in `averif plan`).
  Portable SPICE `.cir` testbenches render an auxiliary `circuit.cir`
  (`Rendered.extra_files`) loaded via `include "circuit.cir" lang=ngspice`
  (requires VACASK 0.4+ built with Cadnip foreign parsers). SPICE `.op`, `.dc`,
  `.ac`, `.tran`, and `.noise` templates translate into native VACASK `control`
  statements; SPICE PWL sources (including `.param` expressions and `dc`/`ac`
  prefixes) are lifted to native `vsource`/`isource` lines in `top.sim`.
- **Selective saves & output formats:** Emits `save v(...)/i(...)` (or
  `dv(...)/di(...)` for AC) unless `save=["*"]`, and reads VACASK binary `.raw`
  files via `averif.sim.raw.read_raw`. Maps VACASK `acstb` loop gain (`w`) to
  `loopGain`, takes \(\sqrt{\text{onoise}}\) for `onoise_spectrum`, and
  extracts transistor operating points via `print hierarchy` +
  `print instance(...)` for standalone `op` analyses.
- **Monte Carlo & OSDI:** Wraps MC trials in `mc mc1 samples=1 seed=<N> lh=0`.
  Uses `[simulator.vacask]` (`binary`, `options`, `num_threads`, `blas_threads`)
  and `[corners.vacask.files]`. When `lang=ngspice` is active alongside a
  custom `psp103.osdi` (e.g. IHP SG13G2 PSP 103.8), a run-local
  `--extra-tomlfile` aliases `psp103v4.osdi` to the same realpath so CADNIP's
  auto-load does not collide. One `osdi/` directory compiled with VACASK 0.4's
  bundled `openvaf-r` (OSDI 0.5) is shared by both `ngspice-47` and `vacask 0.4`.

---

## 15. Generic measure library (`averif.lib`)

Built-in measures importable in `spec.py` without a project `measures.py`
(used by `ihp_ota_basic` and the `averif init` templates). Each has its
equation in the docstring and a `SyntheticContext` test in
`tests/test_lib_measures.py`; the table with defaults is in
[`measures.md`](measures.md).

- `lib.dc_gain(out, in_p, in_n=None)` — open-loop DC gain (dB) at 1 Hz from
  `ac`. AC waves carry magnitude and phase, and the inputs subtract as
  phasors, so a ±0.5 V differential drive counts as 1 V.
- `lib.phase_margin(probe=...)` — phase margin (deg) from `stb`
- `lib.loop_phase_margin(wave)` — the same definition for exploration code:
  `180 + phase` at the falling 0 dB crossing. Phase is the companion channel.
  Returns `None` when that channel is missing or the gain does not cross 0 dB,
  so a script does not format a missing unity-gain frequency. `lib.phase_margin`
  turns `None` into `invalid(...)`.
- `lib.quiescent_current(supply=...)` — supply current (A) from `dcop`
- `lib.bandwidth_3db(out)` — half-power frequency (Hz), \(|H(f_{ref})|/\sqrt{2}\)
- `lib.gain_bandwidth(out, in_p=None, in_n=None)` — 0 dB crossing (Hz)
- `lib.slew_rate(out)` — 10–90 % slope of the first large edge (V/s; limits
  such as `gt("10 V/us")` parse)
- `lib.settling_time(out, tol=0.01, t_step=0)` — time after `t_step` until the
  wave stays inside the band (s); `invalid` when the run ends before it settles
- `lib.psrr(out, supply)` / `lib.cmrr(out)` — rejection ratios (dB) from two
  AC analyses the design declares (`ac` plus `ac_psrr` / `ac_cm`)
- `lib.integrated_noise()` — \(\sqrt{\int S^2\,df}\) over the noise sweep (V)
- `lib.delay(start, stop, level=0.5, edge_start="auto", edge_stop="auto")` — (s)
- `lib.offset_bisection(analysis, param, observe, lo, hi, tol, level)` —
  voltage parameter at the trip point (V)

`Wave.crossing` interpolates in \(\log x\) on a geometric grid (`.ac dec`) and
linearly otherwise. Measures the library does not cover belong in the project
`measures.py`.

---

## 16. Testing strategy

1. **Synthetic measure unit tests (`SyntheticContext`):**
   Every project measure in `measures.py` has a fast `pytest` unit test using
   `averif.testing.SyntheticContext(params=..., needs=..., waves=...)` that
   calls the measure function directly with synthetic waveforms (including
   edge/failure cases returning `invalid(...)`) and asserts both the numeric
   result and attached `marks`. `needs` values and `waves` may be callables
   (of the need overrides, or of `(analysis, params)`) so bisections and
   searches run against a synthetic circuit; `corner=` / `mc=` set the
   condition, and `sim_calls` records every requested simulation.
2. **Framework & planner tests (`fake` simulator):**
   Tests condition expansion, trace-mode `Context` dependency resolution,
   deduplication, unit mismatch errors, unknown parameter/role errors,
   content-hash caching, `averif check --from` recomputation, `flock` slot
   contention, and deterministic `scorecard.yaml` / `scorecard.md` output.
3. **Simulator integration tests (`@pytest.mark.ngspice`, `@pytest.mark.vacask`, `@pytest.mark.spectre`):**
   Round-trip checks on `examples/ihp_ota_basic`, `examples/ihp_comparator_adv`,
   `examples/vacask_native` (pure `.sim`, no CADNIP), and `tests/test_vacask_adapter.py`
   (native `ac`/`tran`/`acstb`, OP oppoints, MC seeds, ngspice correlation), plus
   `psfbin` vs. `psfascii` numerical equivalence. The `averif init` templates run
   under ngspice in `tests/test_init.py`, including the OTA input polarity and
   the RC pole.
4. **Nox sessions (`noxfile.py`) — ngspice default, VACASK & Spectre sessions:**
   Nox is a thin front-end over the markers above, reusing the `./venv`
   interpreter (`venv_backend="none"`); simulator binaries come from `PATH`.
   Bare `nox` (`ci`) runs unit + ngspice + the ngspice example smoke matrix
   (`tests/test_examples_smoke.py`). `vacask` runs all live VACASK tests
   (native `.sim` runs on any VACASK binary; `.cir` tests skip cleanly when
   Cadnip is absent). `examples_ngspice`/`examples_vacask`/`examples_spectre`
   run just the smoke matrix on one engine; `spectre` and `all` (everything,
   all engines, correlations) are explicit opt-ins. `tests/conftest.py`
   skip-marks `spectre` tests unless `--with-spectre` /
   `AVERIF_WITH_SPECTRE=1`, so no default invocation can burn a license;
   ngspice sessions preflight the binary and compiled OSDI and fail loudly
   rather than skipping green. GitHub CI (`.github/workflows/ci.yml`,
   installing VACASK 0.4 and compiling shared OSDI 0.5 models for both
   `ngspice` and `vacask`) runs `python3 -m nox -s ci vacask`.

---

## 17. Multi-block scaling & porting reference designs

Multi-design loading is live: `designs/<name>/design.toml` **or** flat
`design.toml` (not both), optional `based_on`, `averif list designs`. Proven on
`ihp_ota_basic` (`ota_5t` / `ota_5t_wide`), and full multi-stage block
verification is proven on `ihp_pixel_fe` (CSA + discriminator + 5-bit trim).
Variants (topology twins or pre-layout vs post-layout extracted netlists) share
top-level `spec.py` / `measures.py` and use `averif compare` across labeled
invocations.

---

## 18. Milestones and acceptance criteria

Each milestone ends with `pytest` passing.

- **M0. UX & Examples — done.** Bundled IHP SG13G2, `ihp_ota_basic`,
  `ihp_comparator_adv`.
- **M1. Core + fake — done.** Planner, fake sim, scorecards, CLI
  (`list`/`plan`/`run`/`check`/`report`), `SyntheticContext`.
- **M2. ngspice + store — done.** Content-addressed waves via `sim_index.jsonl`,
  `sim/ngspice.py`, `cache gc`. OTA S1/P1 on OSDI.
- **M3. spectre + scheduler + slots — done.** Parallel DAG, `flock` slots,
  `sim/spectre.py` (mixed decks, psfbin, `stb`, MC, ahdlcmi). Both examples
  under a shared slot cap.
- **M4. Plots & schematics — partial.** `@measure.figure` / `.analytic`,
  `publish`, RNL schematic embed. Still open: default worst-case waveform PNGs
  with marks; schemdraw OpPoint path.
- **M5. Interactive viewer — deferred.** FastAPI + uPlot; see
  [`roadmap.md`](roadmap.md).
- **M6. Compare, sweep, tags — done.** `compare` (+ `compare.md`),
  `sweep` (shared invocation/timer, true base params), `--tags` / `--profile`.
  Compare viewer tab waits on M5.
- **M7. Reference pixel project — done.** `examples/ihp_pixel_fe/`
  (CSA + disc + 5-bit trim) on ngspice `--profile signoff`; the fake engine
  does not model it.

---

## 19. Decisions and open points

1. **Verification language:** Pure Python (`spec.py` + `measures.py`), plus
   high-level Python API (`averif.plan`, `averif.run`, `averif.sweep`,
   `averif.simulate`) and pluggable simulator registry (`register_simulator`).
2. **Testbench & templating:** SPICE `.cir` default + Spectre `.scs` extensions;
   identifier-only `{name}` regex substitution (no Jinja2 in netlists).
3. **Result contract:** `results.parquet` + `scorecard.yaml` + `plan.md` +
   `scorecard.md` + `devices.md` + `events.jsonl` + `timing.md` + `assets/`
   (no CSV or duplicate JSON scorecards).
4. **Dependencies:** Core requires `numpy`, `pandas`, `pyarrow`, `pyyaml`,
   `pydantic>=2.0`, `psf-parser`, and `matplotlib` (all permissive
   licenses). Neither Plotly nor Jinja2 is a
   dependency. Netlists stay identifier-only `{name}` substitution. The viewer
   (FastAPI + uPlot) is deferred with M5.
5. **Schematics:** RNL 0.4 embed on scorecard is live when `rnl` is installed.
   Schemdraw OpPoint and an M5 Schematic tab remain optional; Virtuoso/xschem
   stay authoring SoT.
6. **Check tags / profiles — decided & implemented:** `tags=[...]` plus
   `--tags` / `--profile smoke|opt|signoff`. Profiles are filters over one Spec
   (not alternate Specs). Do not overload `informative=True` for skipping.
   Record the filter in plan/scorecard; keep `--only` as the ID override.
7. **Single-file flat config (open):** Optional later `averif.toml` for
   single-design projects. Keep project + design split for multi-design.
8. **Example vs framework tests (open):** Keep project-local `tests/` for
   custom measures. Add full-flow dual-engine integration tests (`ngspice` +
   `spectre`) exercising the complete CLI/API loop (see [`roadmap.md`](roadmap.md)).
9. **Open gaps:** See [`roadmap.md`](roadmap.md) for the prioritized IC
   designer & dual-engine flow roadmap (`run.oppoint()`, portable stability,
   MC `cpk`/`mean-3std`, multi-corner CLI, invocation-pinned `check --from`,
   post-layout PEX flow, FFT/distortion & RF analyses).

