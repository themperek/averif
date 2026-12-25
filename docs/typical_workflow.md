# Typical verification workflow

`averif` is a **tool** for professional designers: it measures, caches, and
writes reports. The designer (and any AI they use) owns judgment — limits,
when to smoke vs signoff, sizing, and topology. Nothing here is an enforced
methodology; the sketches below are habits that many teams find useful, not
rules the framework polices.

Architecture details live in [`architecture.md`](architecture.md).

## Two loops (do not confuse them)

```text
┌─ AI / designer decision loop (outside averif) ─────────────────────┐
│  read report → choose sizing / topology / next sweep → edit files  │
│       │                                                            │
│       ▼                                                            │
│  ┌─ averif execution (deterministic, zero AI tokens) ───────────┐  │
│  │  plan → simulate → measure → scorecard / sweep / compare     │  │
│  └──────────────────────────────────────────────────────────────┘  │
│       │                                                            │
│       └── durable Markdown report ──► back to AI / designer        │
└────────────────────────────────────────────────────────────────────┘
```

The **iteration loop is real**; it is AI + designer making decisions. What
averif deliberately does **not** own is a built-in **numeric closed-loop
optimizer** (auto Nelder–Mead / Bayesian sizing inside the framework). An
external optimizer script may call `averif` repeatedly the same way an agent
does — that still counts as “outside.”

## What averif owns vs what it does not

| Owns (deterministic) | Does not own |
| :--- | :--- |
| Plan → simulate → measure → scorecard | Drafting the circuit from literature |
| Cached sims, honest `PASS` / `FAIL` / `not_evaluated` | Deciding the next `W`/`L`/`ibias` or topology |
| Labels, keep, compare of invocations | Virtuoso / xschem as schematic editor |
| Parameter **sweeps** with reviewable sensitivity reports | Auto-picking the “best” sweep point |
| One-off `averif sim` (one corner, one parameter point, waves or operating point) | Deciding which node to inspect |
| Durable Markdown reports for `run` / `sweep` / `compare` | Relying on terminal scrollback as the review artifact |

AI proposes `spec.py`, `measures.py`, testbenches, sizing, or topology edits
**after reading a report**. Runtime (`plan` / `run` / `sim` / `sweep` / `check` /
`report` / `compare`) stays pure Python.

## Labels vs tags vs sweeps

| Concept | Meaning | Example |
| :--- | :--- | :--- |
| **Label** | Named pointer to a whole **invocation** (scorecard + waves) | `averif keep --as opt_v1` then `averif compare opt_v1 latest` |
| **Check tag / profile** | Filter which **checks** run in one plan (same idea as `--only`) | `--profile smoke` or `--tags opt` |
| **Sweep** | Explore design / bias **parameters** under a check subset | `averif sweep … --vary ibias=10u:40u:4` |

Every successful `run` retargets `latest` and `current`. Pin interesting
results with `keep`; compare later without re-simulating the baseline.

### Reviewable reports (run / sweep / compare)

The AI/designer loop only works if decisions are made from a **report**, not a
terminal dump.

| Command | Report to review | Notes |
| :--- | :--- | :--- |
| `run` | `scorecard.md` (+ `scorecard.yaml`, `assets/`) under the invocation | Durable; `publish` copies into git `reports/` |
| `sweep` | Same invocation tree, with a **sensitivity / margin table** in `scorecard.md` | Keepable / publishable like a normal run |
| `compare A B` | Prints Markdown and writes `compare.md` under invocation B | Reviewable without relying on terminal scrollback |

After a sweep or compare: open the report → decide (pick a point, adopt a
topology, discard, or sweep again).

## Example loop (optional habit, not a gate)

One common way to use the tool — skip, reorder, or rename stages as you like:

```text
task / literature
       │
       ▼
   smoke DUT+TB ──► waveforms OK?
       │
       ▼
   initial spec.py + measures.py
       │
       ▼
   verify (run) ──► FAIL / not_evaluated? ──► AI/designer reads scorecard
       │
       ▼
   optimize: sweep (limited checks) → AI/designer picks → run → keep → compare
       │
       ▼
   signoff (full suite) → keep / publish
       │
       └── topology change (spec miss or investigation) → re-loop from smoke
```

### 1. Task / literature

Start from a designer goal (“build a hybrid pixel frontend”, “verify this OTA”)
and whatever is available: prior IP, a paper, or a sketch. Capture rough
requirements (gain, current, delay, trim range) even if numbers are provisional.
An agent may draft the first DUT/TB/spec from that brief.

### 2. Smoke — make it simulate

Goal: one corner, few checks, real waveforms. Not a PVT campaign.

```bash
cd examples/ihp_ota_basic
averif plan ota_5t --only P1 --corner tt
averif run  ota_5t --only P1 --corner tt --sim fake      # bundled stand-in, not a circuit result
averif run  ota_5t --only P1 --corner tt --sim ngspice   # or spectre when it is on PATH
averif keep --as smoke_ok
```

Use `--profile smoke` and/or `--only` as you prefer. Fix the netlist /
testbench until the smoke check evaluates (even if it `FAIL`s the limit —
that is still progress vs `not_evaluated`).

### 3. Initial specification

Write or refine `spec.py` (limits, corners, sweeps, MC) and `measures.py`
(linear `@measure` functions). Prefer literature / designer numbers; mark
uncertain requirements as `status="proposed"` or `informative=True` so they
appear on the scorecard without forcing a hard fail of the verdict.

Unit-test custom measures with `SyntheticContext` (see
`examples/ihp_comparator_adv/tests/`).

### 4. Verify — find what fails

```bash
averif run ota_5t --sim spectre          # or ngspice / fake
averif status                            # progress.txt
averif why S1                            # failing conditions, deduped reason, sim.log path
# Read store/invocations/.../scorecard.md  ← decision input for AI/designer
averif keep --as baseline_v1
```

Treat statuses honestly:

- **FAIL** — measured, limit missed → sizing work, or a topology experiment.
- **not_evaluated** — missing waveform, wrong simulator for that analysis, or
  broken measure → fix infrastructure, do not “optimize” past it.
- **PASS** — keep moving; do not expand the suite until smoke/opt are stable.

### 5. Optimize with sweeps (limited checks)

This is a common **inner AI/designer decision loop**. Stay on a cheap check
subset (`--profile opt` and/or `--only`). Averif runs the sweep and writes a
sensitivity report; the agent (or designer) chooses the next point — averif
does not auto-size.

```bash
averif sweep ota_5t --profile opt --vary ibias=10u:40u:4 --sim spectre
averif keep --as sweep_ibias
# Review scorecard.md sensitivity table (and assets/), then pick a point
averif run ota_5t --profile opt --set ibias=25u --sim spectre
averif keep --as opt_v1
averif compare baseline_v1 opt_v1
# Review compare.md under the B invocation (also printed to stdout)
```

Check-level `over=` / `points=` in `spec.py` already expand Cartesian
condition spaces (e.g. temperature × cload). That is **requirement coverage**,
not a substitute for design-parameter sweeps (`ibias`, device `W`/`L`, trim
code). Design sweeps belong in `averif sweep` / `--set`.

After each promising edit: `run` → `keep --as opt_n` → `compare` against the
previous keep → AI/designer reads the compare report → repeat until margins
look acceptable on the opt subset.

### 6. Signoff — full suite

```bash
averif run ota_5t --sim spectre          # all checks; later --profile signoff
averif keep --as signoff_v1
averif publish signoff_v1                # optional: copy into reports/
```

Do not treat an `--only` / opt PASS as signoff. When profiles exist, the active
filter is recorded in `plan.json` / `scorecard.yaml` so a cheap PASS cannot be
confused with a full campaign.

### 7. Topology change

Change the circuit when sweeps cannot meet the spec **or** when you simply
want to investigate another idea (literature variant, risk reduction, noise /
power trade, “what if we cascode?”). Meeting limits is one reason; curiosity
and comparison are equally valid. Keep the old invocation labeled so you can
always go back:

```bash
averif keep --as topo_a_signoff    # before rewriting the DUT
# Edit dut/ / design.toml, or add designs/<name>/ for a topology twin
averif run ota_5t --only P1 --corner tt --sim spectre
averif keep --as topo_b_smoke
averif compare topo_a_signoff topo_b_smoke
# AI/designer reviews compare.md / scorecards, then keep, discard, or iterate
```

A topology experiment does not have to go all the way to signoff: smoke or a
short opt sweep on the new DUT, `compare` against the labeled baseline, then
either keep exploring, adopt the new topology, or discard it and return to the
kept baseline.

Prefer `designs/<name>/design.toml` when two topologies — or a **pre-layout
schematic** and a **post-layout extracted netlist** — share one `spec.py`
(see `ihp_ota_basic`: `ota_5t` and `ota_5t_wide`, with `based_on = "ota_5t"`).
Flat `design.toml` still works for single-design projects. Sequential edits
plus labels remain fine; content-addressed decks under `store/` retain the
exact netlists that ran.

### 8. Cross-simulator correlation (ngspice ↔ VACASK ↔ Spectre)

Because portable `.cir` testbenches and analysis templates run on all three
engines (ngspice, VACASK 0.4+ with Cadnip, and Spectre), you can iterate
quickly on open-source simulators and cross-check signoff against Spectre on
the same `spec.py`:

```bash
averif run --profile opt --sim ngspice --as ng_opt
averif run --profile opt --sim vacask --as vk_opt
averif run --profile opt --sim spectre --as sp_opt
averif compare ng_opt sp_opt
```

### 9. Re-loop

New topology → smoke → (optional) refine spec → verify → sweep/opt → signoff
(or stop after a comparative investigation). Prefer comparing durable reports
(`averif compare`) over anecdotes. For scripted sweeps or automated test
harnesses, call `averif.plan()`, `averif.run()`, `averif.sweep()`, and
`averif.simulate()` directly from Python.

## Worked sketch on `examples/ota_full_flow` and `examples/ihp_ota_basic`

For a fast, zero-PDK walkthrough that runs every stage below on stock ngspice
(and on Spectre including `stb`/`iprobe`), start with
[`examples/ota_full_flow/README.md`](../examples/ota_full_flow/README.md)
(tested end-to-end by `tests/test_full_flow.py`). On the IHP SG13G2 PDK:

| Stage | Command sketch | Notes |
| :--- | :--- | :--- |
| Smoke | `run ota_5t --profile smoke --corner tt --sim fake` | S1+P1; filter recorded on scorecard |
| Spec | `spec.py` S1/S2/P1 tagged smoke/opt/signoff | S2 needs Spectre (`stb` / `iprobe`) for real stb |
| Verify | `run ota_5t --sim spectre` | Full suite; read `scorecard.md` |
| Opt | `sweep … --profile opt --vary ibias=…` | Sensitivity table in `scorecard.md`; designer picks |
| Keep / compare | `keep --as opt_v1` / `compare smoke_ok opt_v1` | Writes `compare.md` under B |
| Signoff | `run` with `--profile signoff` or no filter | Then `keep --as signoff_v1` if you want |

Comparator example (`ihp_comparator_adv`): smoke with a single delay condition;
full O1 (MC) / C1 / R1 only at signoff. Same label / compare habits.

## Implementation status (honest)

| Workflow piece | Status |
| :--- | :--- |
| `plan` / `run` / `check --from` / `report` / `status` / `why` / `waves` | Done |
| `--only`, `--corner` (single), `--set` | Done |
| Labels, `keep`, `compare`, `publish`, `cache gc` | Done (`compare` also writes `compare.md` under B) |
| Check tags / `--profile smoke\|opt\|signoff` | Done (filter + provenance; not enforced) |
| `averif sweep --vary …` + sensitivity in `scorecard.md` | Done (base params & base `set=` preserved; single invocation timer) |
| `averif sim` one analysis, same rendering, waves or operating point | Done |
| Multi-design `designs/<name>/` (topology & pre/post-layout variants) | Done (`ota_5t` / `ota_5t_wide`; flat layout still OK) |
| High-level Python API (`averif.plan`, `run`, `sweep`, `simulate`) | Done |
| `run.oppoint()` MOS tables & portable Tian stability (`lib.tian_phase_margin`) | Done |
| Multi-corner CLI (`--corner tt,ss,ff`), `mean-3std`/`cpk`, RF analyses | Planned — see [`roadmap.md`](roadmap.md) |
| Numeric closed-loop optimizer inside averif | Non-goal; AI/designer loop (or external script via Python API) is intentional |

### Walk notes (OTA, `--sim fake`)

- `--profile smoke` selected S1+P1; scorecard shows `Filter: profile=smoke`.
- `averif sweep --profile opt --vary ibias=10u:40u:3` wrote a **Sensitivity** table; aggregate exit code is non-zero when any sweep point fails a limit (use `;` not `&&` if you still want to `keep` that invocation).
- `averif compare smoke_ok opt_v1` printed the diff and wrote `compare.md` under the opt invocation; filter provenance appears on both sides.

### Walk notes (real sim, ngspice)

OTA (`ihp_ota_basic`), smoke → sweep `ibias=10u:30u:3` → keep → `--set ibias=15u` → compare (labels `real_*`):

| Smoke | Sweep overview | Opt (`ibias=15u`) |
| :--- | :--- | :--- |
| S1 **FAIL** 23.42 dB / P1 **PASS** 40.26 µA | P1 worst **FAIL** 59.11 µA @ 125 °C, `ibias=30u` | S1 **FAIL** / P1 **PASS** 30.71 µA |

Durable compare: `store/invocations/…__real_ng_opt/compare.md` (kind + vary notes; P1 differs because sweep reports worst-across-grid).

Comparator smoke (`--profile smoke --corner tt`): ngspice C1 **PASS** 230 ps (`real_cmp_smoke`).

Quirks worth knowing: sweep exit ≠ 0 when any grid point fails (use `;` instead of `&&` if you still want to `keep` that invocation).

## Related docs

- [`architecture.md`](architecture.md) — CLI (§13), tags (§7.1), milestones (§18)
- [`user_guide.md`](user_guide.md) — install, init, run
- [`../examples/README.md`](../examples/README.md) — inverter, OTA, comparator, and pixel layouts
- [`../AGENTS.md`](../AGENTS.md) — doc map + Spectre / ngspice / VACASK ops
