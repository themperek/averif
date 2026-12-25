# User guide

Start with the RC project in the [README](../README.md): `averif doctor`,
`averif init hello`, `averif run`. This page covers writing a specification,
running day-to-day verification, and using ngspice, VACASK, and Spectre.

## What a project is

One directory, four core files (plus your `dut/`, `tb/`, and `analyses/`):

| File | Answers |
| :--- | :--- |
| `project.toml` | Simulator defaults/options, optional corner files, license slot cap, store path |
| `design.toml` | Netlist, testbenches, analyses, signal roles, parameters (or `designs/<name>/design.toml` for variants) |
| `measures.py` | How waveforms become one number. Skip it when `averif.lib` already has the measure |
| `spec.py` | What must be true: check IDs, measures, limits, PVT/MC conditions, dependencies, and tags |

`averif run` expands every check, simulates, measures, and writes
`store/invocations/…/scorecard.md` (alongside `scorecard.yaml`,
`results.parquet`, `devices.md`, `timing.md`, and `assets/`). Statuses are
`PASS`, `FAIL`, `NOT_EVALUATED`, `NOT_USABLE`, or `INFO`. A missing simulator
or broken deck is `NOT_EVALUATED`, never a pass. Exit codes are `0` (`PASS` or `INFO`),
`1` (`FAIL`), `2` (`INCOMPLETE`), `3` (config/plan/CLI error).

## Writing a spec (`spec.py`)

A specification is pure Python. Every requirement is one `spec.check(...)`
binding directly to a `@measure` function (from `averif.lib` or your
`measures.py`):

```python
from averif import MonteCarlo, Spec, ge, gt, in_range, le, lib, lt
from measures import input_offset, prop_delay

spec = Spec("StrongARM Comparator")

O1 = spec.check(
    id="O1",
    text="Input offset voltage spread < 5 mV (1 sigma)",
    measure=input_offset,
    limit=lt("5 mV"),
    mc=MonteCarlo(samples=100, stat="std", variations="mismatch"),
    corners=["mc"],
    tags=["signoff"],
)

C1 = spec.check(
    id="C1",
    text="Propagation delay < 100 ps across overdrive and PVT",
    measure=prop_delay,
    limit=lt("100 ps"),
    over={"overdrive": ["10m", "20m", "50m"], "temperature": ["-40", "27", "125"]},
    corners=["tt", "ss", "ff"],
    requires=[O1],
    tags=["smoke", "opt", "signoff"],
)

P1 = spec.check(
    id="P1",
    text="Quiescent current within [15 uA, 45 uA]",
    measure=lib.quiescent_current,
    args={"supply": "role:supply"},
    limit=in_range("15 uA", "45 uA"),
    corners=["tt", "ss", "ff"],
    tags=["smoke", "opt", "signoff"],
)
```

Key `spec.check(...)` options:

| Field | Purpose |
| :--- | :--- |
| `id`, `text` | Requirement ID (`"S1"`, `"C1"`) and human-readable statement on the scorecard |
| `measure`, `args` | `@measure` callable plus static keyword arguments (e.g. `{"out": "role:output"}`) |
| `limit` | `gt(...)`, `ge(...)`, `lt(...)`, `le(...)`, `in_range(lo, hi)`, or `None` when `informative=True`. Units are checked against `@measure(unit=...)` at plan time |
| `corners` | Corner names (defaults to `project.toml [corners].default`, or `nominal` when `[corners]` is omitted) |
| `over` | Dict of parameter or measure-argument lists; expanded as a Cartesian product |
| `points` | Explicit list of co-varying condition dicts (`[{"vdd": "1.1", "temp": "125"}, ...]`) |
| `fixed` | Constant parameter/argument overrides held across all points of this check |
| `worst` | Aggregation over conditions: `"min"`, `"max"`, `"maxabs"`, or `"all"`. Inferred from `limit` when omitted (`gt`/`ge` → `"min"`, `lt`/`le` → `"max"`, `in_range` → `"all"`) |
| `mc` | `MonteCarlo(samples=N, chunk=25, stat="std"\|"mean"\|"min"\|"max"\|"mean+3std", variations="mismatch"\|"process"\|"all", seed=42)` — `seed` defaults to 42 (per-sample pinning); set `seed=None` for the simulator RNG default. Non-bisect Spectre MC runs in `chunk`-sized `numruns` batches |
| `requires` | Companion `Check` objects (or IDs). If any fails or is `NOT_EVALUATED`, this check becomes `NOT_USABLE` |
| `tags` | Intent labels for filtering (`--profile smoke` → `{smoke}`, `opt` → `{smoke, opt}`, `signoff` → all checks; or `--tags ...`) |
| `informative` | `informative=True` excludes the check from the overall verdict (an all-informative run gets verdict `INFO`, exit code `0`). |
| `status` | `status="proposed"` marks a provisional requirement without changing its verdict. The default is `"confirmed"`. |
| `plot` | `plot=False` suppresses scorecard waveform/custom figures for this check (default `True`). |

**Multi-design & topology / pre-vs-post-layout variants:** use either flat
`design.toml` **or** `designs/<name>/design.toml` (not both). Variants share
one `spec.py` and `measures.py`, and may declare `based_on = "reference"` (for
example `designs/ota_5t/` vs `designs/ota_5t_wide/`, or `designs/schematic/` vs
`designs/post_layout/`).

## Corners and simulator options

Corners are optional. A project with no `[corners]` table runs one condition
named `nominal` and includes no model file. That is what `averif init` creates.

A foundry project lists per-engine corner files and optional simulator
convergence/format settings in `project.toml`:

```toml
[simulator]
default = "ngspice"
# setup = "~/sim_setup.sh"      # optional shell script sourced before simulator launch
max_jobs = 8
timeout = 600                   # seconds per simulator process; 0 disables the limit
slots_dir = "~/.averif/slots"

[simulator.ngspice]
binary = "ngspice"
num_threads = 1                 # threads inside one ngspice; cores ≈ max_jobs × this (omit for ngspice default)
options = { reltol = "1e-4", abstol = "1e-12" }

[simulator.vacask]
binary = "vacask"
# num_threads = 1               # OpenMP threads (OMP_NUM_THREADS)
# blas_threads = 1              # OPENBLAS_NUM_THREADS / MKL_NUM_THREADS
# options = { reltol = "1e-4" }

[simulator.spectre]
binary = "spectre"
rawfmt = "psfbin"               # or "psfascii"
# verilog_a = ["va/model.va"]   # emits ahdl_include lines automatically
options = { reltol = "1e-5", vabstol = "1e-8", iabstol = "1e-13" }  # only these are emitted; omit keys for Spectre defaults

[corners]
default = ["tt"]
files = { tt = "pdk/tt.scs", ss = "pdk/ss.scs", ff = "pdk/ff.scs", mc = "pdk/mc.scs" }

[corners.ngspice]
files = { tt = "pdk/tt.cir", ss = "pdk/ss.cir", ff = "pdk/ff.cir", mc = "pdk/mc.cir" }

[corners.vacask]
files = { tt = "pdk/tt.sim", ss = "pdk/ss.sim", ff = "pdk/ff.sim", mc = "pdk/mc.sim" }
```

`[simulator].timeout` defaults to 600 seconds. Use a non-negative integer.
For example, `timeout = 1200` gives ngspice 20 minutes per process. Spectre
adds its licence queue allowance (`AVERIF_SPECTRE_LICENSE_WAIT`, default
1800 seconds) to that limit. Setting `timeout = 0` disables averif's process
timeout but leaves Spectre's own licence queue limit in place.

On a shared Spectre pool, add these optional lines to `[simulator.spectre]`:

```toml
license_check = "./check_license.sh"
license_check_timeout = 1800  # seconds from the first check, including retries
```

Use a trusted executable script. Averif resolves relative paths from the project
root and runs the script there directly, with no arguments or shell expansion.
Only uncached Spectre jobs run the check. The script's exit code decides:

- `0`: launch one job.
- `1`: release the slot and retry after about five seconds.
- `2` or any other exit code: stop this job. Write the reason to stderr.

The overall wait limit defaults to 1800 seconds (positive integers only).
A missing script, a probe taking more than 10 seconds, or an expired wait
leaves dependent checks `NOT_EVALUATED`. This wait is separate from `timeout`.
Omit `license_check` to disable the hook.

For example, to leave two licences free, a script could return `0` only when
at least three are free for a one-licence job. This is advisory: another job
can claim a licence between the check and checkout. Only the licence manager
can guarantee a reserve.

A check that names a corner without a configured file fails at plan time.
Unknown keys in `project.toml` or `design.toml` are rejected with a
`ConfigError` so typos are caught immediately.

## Day-to-day commands

```bash
averif plan                         # expand checks + trace DAG without simulating
averif run                          # simulate, measure, write scorecard.md, update latest
averif show                         # print latest scorecard.md (or pass label / --path)
averif status                       # live progress.txt (default: latest)
averif why C1                       # failing conditions, deduped error, sim.log path
averif waves C1 --raw               # resolve raw/PSF paths for C1 (including cache hits)
averif keep --as smoke_ok           # pin invocation and postfix dir name (__smoke_ok)

# override a parameter or sweep a grid:
averif run --set r=1.2k --as r_1k2
averif sweep --vary c=100n:200n:5 --profile opt
averif compare smoke_ok r_1k2       # prints diff and writes compare.md under r_1k2

# remeasure or regenerate reports without simulating:
averif check --from smoke_ok        # recompute measures from cached waveforms
averif report smoke_ok              # rebuild scorecard.md, assets/, devices.md
averif publish smoke_ok             # copy scorecard + assets/ into reports/

# ad-hoc single simulation (does not touch latest or write a scorecard):
averif sim --analysis dcop --corner ss --set ibias=20u --devices
averif sim --analysis ac --save role:output --plot

# inspect project / prune old raw/ waveforms and *.ahdlSimDB compile trees:
averif list [designs|checks|measures|analyses|testbenches|labels]
averif cache gc --keep-days 30
```

`--profile smoke` runs checks tagged `smoke`; `--only B1,P1` runs specific IDs;
`--corner ss` overrides the corner list for a quick check.

## Multi-engine flows (ngspice, VACASK, and Spectre)

`project.toml` sets `[simulator].default`. Pass `--sim ngspice`, `--sim vacask`,
or `--sim spectre` to switch engines on the exact same `spec.py` and `design.toml`:

- **Portable SPICE benches (`.cir`)** and `.cir` analysis templates (`.op`,
  `.dc`, `.ac dec`, `.tran`, `.noise`) run on **ngspice**, **VACASK** (0.4+
  built with Cadnip foreign parsers), and **Spectre**. VACASK includes the
  SPICE deck via `include "circuit.cir" lang=ngspice` and translates analyses
  into native `control` blocks; Spectre wraps SPICE testbenches in
  mixed-language `top.scs` decks.
- **VACASK-native benches (`.sim`)** — including native `acstb` loop-gain
  stability — run on any VACASK binary without Cadnip (see
  `examples/vacask_native/`) and stay `NOT_EVALUATED` under `--sim ngspice` or
  `--sim spectre`.
- **Spectre-native benches (`.scs`)** — such as `stb` with `iprobe` — stay
  `NOT_EVALUATED` under `--sim ngspice` and `--sim vacask`, and run when you
  pass `--sim spectre`. Each simulator binary must be on `PATH` (`averif doctor`
  checks availability).
- **Monte Carlo:** Spectre supports `variations="mismatch"`, `"process"`, and
  `"all"`. Non-bisect Spectre MC checks automatically run in `MonteCarlo.chunk`
  batches (default `25`, `numruns=chunk firstrun=...`, bit-exact per draw),
  while `ctx.bisect()` stays single-draw (`numruns=1`). ngspice and VACASK
  currently support `variations="mismatch"` via their `mc` corner (`mc`
  analysis with per-sample seed pinning on VACASK). Each corner and sweep
  point gets its own `mc.samples` draws. The
  limit must hold for the requested statistic at **every** condition, even
  with an explicit `worst=`. The scorecard reports the condition with the
  smallest margin and its statistics; `n_points` counts all draws.
  Missing, duplicate, or invalid samples make the check `NOT_EVALUATED`.
  `std` and `mean+3std` require at least two draws per condition.
- **Cross-simulator correlation:** run the same check subset on multiple engines,
  label each run, and diff the scorecards:

```bash
averif run --profile opt --sim ngspice --as ng_opt
averif run --profile opt --sim vacask --as vk_opt
averif run --profile opt --sim spectre --as sp_opt
averif compare ng_opt vk_opt
```

`--sim fake` is an analytic stand-in **only** for the bundled OTA and
comparator examples (`[simulator.fake] model`). Its verdict prints as
`PASS (fake engine, synthetic data)` and `scorecard.yaml` sets
`provenance.synthetic: true`. Any other project that passes `--sim fake` stops
before simulating.

## Python API

For automated test suites, sweeps, or external sizing scripts, `averif` exposes
a high-level Python API alongside the CLI:

```python
import averif

plan = averif.plan("ota_5t", root="examples/ihp_ota_basic", only=["P1"], corner="tt")
res = averif.run("ota_5t", root="examples/ihp_ota_basic", profile="smoke", simulator="ngspice")
print(res.verdict, res.invocation)

sw = averif.sweep("ota_5t", root="examples/ihp_ota_basic", varies=["ibias=10u:30u:3"], profile="opt")
sim = averif.simulate("dcop", root="examples/ihp_ota_basic", design="ota_5t", corner="tt")
```

Custom simulator backends can also be plugged in via
`averif.register_simulator(name, factory)`. Inside `@measure.figure` callbacks,
use `ctx.waves_for(row)` (and `ctx.sims_for(row)`) to load cached waveforms
without manually unpacking the `sims` column.

## IHP SG13G2

`examples/ihp_ota_basic`, `examples/ihp_comparator_adv`, and
`examples/ihp_pixel_fe` use the Open PDK subset in `examples/pdk/ihp_sg13g2`.
ngspice automatically discovers all `*.osdi` files next to the PDK corner
(for IHP SG13G2: `psp103.osdi` and `psp103_nqs.osdi`, or override with
`AVERIF_OSDI_DIR`), and VACASK loads the same shared `osdi/` directory via its
`.sim` corner wrappers (when compiled with VACASK 0.4's bundled OSDI 0.5
`openvaf-r`). `averif doctor` prints the `openvaf-r` compile commands
when OSDI files are missing.

`openvaf-r` is in the public image
[iic-osic-tools](https://github.com/iic-jku/iic-osic-tools). Spectre uses
`ahdl_include` (with shared compile cache under `store/ahdlcmi/`) and does
not need OSDI files.

On the calibrated IHP cards the OTA gain is about 23 dB, so check S1 fails its
38 dB limit. That is the model, not a bug in the scorecard. The pixel
front-end ngspice signoff **FAIL**s (one Monte Carlo pixel). See
[`examples/README.md`](../examples/README.md).

## Where to read next

- [Writing a measure](measures.md) — `@measure`, `Context`, `Wave`, `SyntheticContext`, and `averif.lib`
- [Typical workflow](typical_workflow.md) — smoke → verify → sweep/opt → signoff → topology & pre/post-layout compare
- [Full-flow OTA tutorial (`examples/ota_full_flow`)](../examples/ota_full_flow/README.md) — zero-PDK walkthrough exercising every analysis, MC, sweep, compare, and Spectre `stb`
- [Reference](architecture.md) — file schemas, store layout, CLI, simulator adapters, and Python API
- [Roadmap](roadmap.md) — planned IC verification features, dual-engine gaps, and deferred viewer
