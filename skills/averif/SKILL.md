---
name: averif
description: Set up, run, debug, and extend analog circuit verification with averif (pure-Python specs and @measure functions over native SPICE/VACASK/Spectre netlists on ngspice, VACASK, and Cadence Spectre). Use when the user gives you a SPICE/VACASK/Spectre netlist to verify, asks to create or edit project.toml, design.toml, spec.py, measures.py, or testbenches, wants operating-point tables (run.oppoint), loop-gain stability (Tian, acstb, or stb), Monte Carlo, PVT sweeps, scorecards, or asks how to use averif CLI/Python API. For drawing schematics with `@RNL` comment records in netlists, also use the companion `rnl` skill.
compatibility: Requires `averif` installed in the active Python environment (`pip install averif`, which includes `matplotlib`) and at least one simulator (`ngspice`, `vacask`, or Cadence `spectre`), plus optionally `rnl` for schematics.
---

# averif — Analog Verification for Humans and AI Agents

`averif` verifies analog circuits using **pure Python** (`spec.py` + `@measure`) driving **native SPICE / VACASK / Spectre** netlists and testbenches, with deterministic content-addressed caching (`store/`) and publication-ready scorecards (`scorecard.md`, `scorecard.yaml`, `results.parquet`, `assets/`).

> **Need exact options for the installed version?** Run:
> - `averif guide [overview|cli|project|api|lib|all]`
> - `averif list lib` (live catalog of built-in `averif.lib` measures)
> - `averif <command> --help`
> - `averif doctor` (checks `ngspice`, `vacask`, `spectre`, `rnl`, `matplotlib`, and OSDI models)

## Core Rules (Never Violate)

1. **Zero AI tokens in the execution loop.** You draft/edit `project.toml`, `design.toml`, `spec.py`, `measures.py`, and testbenches, or read scorecards/logs to propose circuit edits. Never call an LLM from inside a measure or spec.
2. **Pure-Python specs and measures.** Specs live in `spec.py` (`Spec`, `spec.check`); custom calculations are linear `@measure` functions in `measures.py` (or built-ins from `averif.lib`). Never invent YAML/TOML spec formats.
3. **Native netlists with `{name}` substitution only.** Testbenches (`tb/*.cir`, `tb/*.sim`, `tb/*.scs`) and analysis templates (`analyses/*.cir`, `analyses/*.sim`, `analyses/*.scs`) are plain SPICE/VACASK/Spectre with identifier-only `{param}` / `{role}` substitution — never Jinja2.
   - **Spectre portability inside `.subckt`:** in SPICE `.subckt` files that may run under Spectre (`simulator lang=spice`), write bare parameter names (`Ibias vdd nbias ibias`, not `{ibias}`).
4. **Honest statuses.** Never silently clamp or invent numbers for failed/unconverged/cutoff circuits — return `invalid("clear reason")` so the check becomes `NOT_EVALUATED`.
5. **Every custom `@measure` needs:** a concise docstring (LaTeX math ok), `run.mark_*` annotations where meaningful, and a fast `SyntheticContext` unit test in `tests/`.
6. **Never shell out to `averif sim` for campaigns.** `averif sim` is for interactive single-point debugging only. For characterization sweeps, measurement correlation, threshold binary searches, or Monte Carlo campaigns, **always** declare checks in `spec.py` (`informative=True`, `over=`, `points=`, `mc=MonteCarlo(...)`) and run `averif run`. Writing a Python wrapper around `averif sim` loses parallelism, caching, `mc_seed`, chunked Spectre MC, scorecards, and figures.

## Workflow: "I Have This Netlist — Set Up and Verify It"

Follow this sequence when a user hands you a circuit netlist (`*.cir` / `*.sim` / `*.scs`):

1. **Check the environment first:**
   ```bash
   averif doctor
   ```
   Confirm which simulator(s) are available (`ngspice`, `vacask`, `spectre`) and whether PDK OSDI models are present.
2. **Inspect the user's netlist:**
   - Identify `.subckt <name> <pins...>`, `.param` defaults, device models (Level-1 vs BSIM/PSP/PDK subcircuits), and supply/bias expectations.
   - Ask the user (or infer sensible defaults and state them clearly) for: supply voltage, bias/load conditions, target specs, and corner model paths.
   - Mark inferred requirements with `status="proposed"` in `spec.check(...)` until confirmed. This labels the requirement but still counts it toward the verdict. Use `informative=True` only for checks that should not affect the verdict.
3. **Scaffold or create the project structure** (see `references/project_and_simulators.md`):
   - Quick start from a template if helpful: `averif init <dir> --template ota` (5T OTA with `dcop`, `ac`, portable Tian `stb`, `OP1`, `measures.py`, and `tests/test_measures.py`) or `--template rc`.
   - Flat single-design layout (`design.toml` at project root) **or** multi-design layout (`designs/<name>/design.toml`) — never both.
   - Keep `dut/` untouched (only copy/reference the DUT), put stimuli/loads in `tb/`, analysis commands in `analyses/`, corners in `models/` (or PDK wrappers), and specs in `spec.py`.
4. **Dry-run the plan (no simulation):**
   ```bash
   averif plan [design]
   ```
   Fix any missing roles, unknown parameters, or bad paths before simulating.
5. **Sanity-check the DC operating point first:**
   ```bash
   averif sim [design] --analysis dcop --devices
   ```
   Inspect node voltages and the MOS operating-point table (`Id`, `Vgs`, `Vth`, `Vov`, `Vds`, `Vdsat`, `Vds-Vdsat`, `gm`, `ro`, `gm/Id`, `region`). Verify every analog core transistor is biased in `SAT` before trusting AC/tran/noise numbers.
6. **Run smoke → inspect → expand to opt/signoff:**
   ```bash
   averif run [design] --profile smoke
   averif show                      # print latest scorecard.md
   averif why <CHECK_ID>            # inspect failing conditions + sim log
   averif waves <CHECK_ID> --raw    # resolve raw/PSF paths (even on cache hits)
   averif sim [design] --analysis ac --plot
   ```
   - Checks with identical measure inputs share one evaluation but are graded separately. A missing required condition makes the affected check `NOT_EVALUATED`.
   - **Monte Carlo:** `samples` applies to each corner and sweep point. The requested statistic must pass at every condition; the scorecard shows the condition with the smallest margin. Missing, duplicate, or invalid draws make the check `NOT_EVALUATED`. `std` and `mean+3std` need at least two draws per condition. `seed` defaults to `42`; use `seed=None` to leave seeding to the simulator. On Spectre, non-bisect MC checks automatically run in chunks of `MonteCarlo.chunk` (default `25`, `numruns=chunk firstrun=...`) while remaining bit-exact per draw; set `chunk=1` for single-draw processes.
7. **Iterate fast without wasting sims:**
   - Re-run measures on cached waveforms after editing `spec.py`/`measures.py`: `averif check` (defaults to `latest`, zero new sims).
   - Pin baselines and diff iterations: `averif keep --as v1`, edit, `averif run --as v2`, `averif compare v1 v2`.
   - Explore design parameters: `averif sweep [design] --vary ibias=10u:30u:5 --profile smoke`.
   - Verify across engines when portable `.cir` benches are used: `--sim ngspice`, `--sim vacask`, and `--sim spectre`.

## Campaigns, Characterization & Correlation (Without Shelling Out)

`spec.py` + `averif run` is **not** limited to pass/fail limits. Use `informative=True` checks with `over=`, `points=`, `mc=MonteCarlo(...)`, `ctx.need()`, `ctx.bisect()`, `@measure.analytic`, and `@measure.figure` for full characterization or silicon-correlation campaigns:

```python
# measures.py
@measure(unit="V")
def v50_threshold(ctx, energy_kev: float):
    vbias = ctx.need(dac_bias, corner="tt", mc=None)       # shared nominal bias (cached once)
    return ctx.bisect(lambda v: hits(ctx.sim("tran", params={"vb": vbias, "vcmp": v}, save=["hit"])),
                      lo=0.2, hi=0.8, tol=1e-3)

# spec.py — campaign sweep + chunked MC (never a loop around `averif sim`)
spec.check(id="GAIN_SWEEP", text="V50 vs energy", measure=v50_threshold,
           over={"energy_kev": [5.9, 17.5, 25.3]}, informative=True, tags=["gain"])
spec.check(id="V50_MC", text="Pixel mismatch (200 draws)", measure=v50_fast_sar,
           corners=["mc"], mc=MonteCarlo(samples=200, chunk=25, stat="std", seed=42),
           informative=True, tags=["mc"])
```

- Run subsets by tag: `averif run --tags gain` or `averif run --only V50_MC`.
- Need all circuit net voltages saved for debugging? Pass `save=["allpub"]` (Spectre public schematic nets, skipping internal device pins) or `save=["all"]` (every node), then run `averif waves <CHECK_ID> --raw` to get the exact PSF file path even on cache hits.

## Schematics via RNL (`* @RNL` 0.4)

`averif run` and `averif report` automatically render `assets/schematic*.svg` whenever the DUT netlist contains `* @RNL` 0.4 comment records and `rnl` is on `PATH` (missing `rnl` warns gracefully and never fails a run).

- To add, edit, or check `* @RNL` records in `dut/*.cir`, **use the companion `rnl` skill** if installed (or see `https://github.com/rich-netlist/rnl`).
- Keep `@RNL` records strictly in comments (`* @RNL { ... }`); the netlist itself always remains the electrical source of truth.

## Reference Files

When installed via `averif skill install`, `references/cli.md` and `references/api.md` are generated directly from the installed Python code. You can also print any section live from anywhere with `averif guide <topic>`:

| File (in installed skill) | Live CLI equivalent | Contents |
| :--- | :--- | :--- |
| [references/cli.md](references/cli.md) | `averif guide cli` | All CLI commands, flags, choices, and Python entry points |
| [references/api.md](references/api.md) | `averif guide api` | Every built-in `averif.lib` measure, `Spec`, limits, `Context`, `Run`, `Wave`, `OpPoint`, `SyntheticContext` |
| [references/project_and_simulators.md](references/project_and_simulators.md) | `averif guide project` | `project.toml`, `design.toml`, testbenches, ngspice/VACASK/Spectre portability, Tian `stb`, RNL |

## Session Retrospective & Framework Feedback

After a **non-trivial verification session** — such as onboarding a new netlist, hitting 2+ simulator/framework snags, writing custom workarounds for functionality `averif` should provide, or completing a full debug/signoff loop (do **not** trigger after short Q&A or routine single commands) — offer a brief **averif Retrospective** (3–5 short bullets):

1. **Friction encountered:** concrete CLI, measure, parser, simulator, or documentation gaps hit during the session.
2. **Suggested improvement:** specific API, built-in `averif.lib` measure, error message, or doc fix.
3. **Offer to report:** ask the user: *"Would you like me to draft a bug report / feature request (or open an issue) for `averif` based on these?"*

**Strict rules for feedback & issues:**
- **Never** file or submit an issue automatically without explicit user approval.
- **Protect circuit & PDK IP:** before drafting any issue body, strip/anonymize all proprietary PDK names, foundry model files/parameters, internal hostnames, and customer netlists. Use only generic terminology and minimal Level-1 / synthetic reproducers.
