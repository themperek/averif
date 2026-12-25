# averif: working notes for agents

This file is for agents changing the framework. People running a verification
read [`README.md`](README.md), [`docs/user_guide.md`](docs/user_guide.md), and
[`docs/measures.md`](docs/measures.md).

## Doc map (read in this order for the task)

| Need | Doc |
| :--- | :--- |
| Contracts, APIs, store, CLI | [`docs/architecture.md`](docs/architecture.md) |
| Designer / AI loop (smoke → sweep → signoff) | [`docs/typical_workflow.md`](docs/typical_workflow.md) |
| How to change the framework | [`CONTRIBUTING.md`](CONTRIBUTING.md) |
| Example layouts | [`examples/README.md`](examples/README.md) |
| PDK corners / OSDI | [`examples/pdk/ihp_sg13g2/README.md`](examples/pdk/ihp_sg13g2/README.md) |
| Deferred viewer & roadmap | [`docs/roadmap.md`](docs/roadmap.md) |

Do **not** invent process from chat history; prefer the docs above.

## Keep docs in sync

When changing simulators, CLI flags, config schemas, examples, `averif.lib`, or
`noxfile.py` / CI sessions, check whether any of these need updating:

- `README.md`, `CONTRIBUTING.md`, `AGENTS.md`
- `docs/architecture.md`, `docs/getting_started.md`, `docs/user_guide.md`,
  `docs/typical_workflow.md`, `docs/measures.md`, `docs/roadmap.md`
- `examples/README.md` (and affected example or PDK `README.md` files)
- `skills/averif/SKILL.md` and `skills/averif/references/` (also checked by
  `tests/test_skills_sync.py`)

## Git

Before `git commit`, check the branch with `git branch --show-current`. On `main` or `master`, stop and ask. Commit there only after an explicit yes for that branch. Publishing files, keeping a reference in the repo, or saving work is not permission to commit on `main`. Other branches: commit only when the user asks for a commit.

Current example results are in [`examples/README.md`](examples/README.md)
(and each example's published `reports/` scorecard). Tests: `./venv/bin/python -m nox` (unit + ngspice +
examples on ngspice; VACASK via `nox -s vacask`; Spectre only via `nox -s spectre`/`all` — see
[`CONTRIBUTING.md`](CONTRIBUTING.md)).

## Spectre

1. The `spectre` binary must be on `PATH`. Spectre tests skip when it is missing.
2. Prefer portable `tb_*.cir` under Spectre when SPICE is enough.
3. Avoid Verilog-A if possible; IHP LV MOS needs `ahdl_include` via `tt.scs`/…
   (`TYPE` on the **model** card, not the instance).
4. `stb` / `iprobe`: own sim request; OTA uses `tb/stb.scs` + `analyses/stb.scs`.
5. Shared AHDL compile: `store/ahdlcmi/`. Regenerate corners with
   `scripts/gen_spectre_corners.py`.

## ngspice

1. Prefer `ngspice` on `PATH`.
2. Compile OSDI into `examples/pdk/ihp_sg13g2/osdi/` (`openvaf-r`; see README).
   Unquoted `pre_osdi` paths; optional `AVERIF_OSDI_DIR`.
3. Corners: `tt.cir`/`ss.cir`/`ff.cir` → `models/cornerMOSlv.lib`.
4. Spectre-only `.scs` benches stay `not_evaluated` under `--sim ngspice`.
5. Missing `rnl`: warn and skip schematic; do not fail the run.

## VACASK

1. Native `.sim` benches work on **any** VACASK binary (no Cadnip required);
   portable `.cir` benches require VACASK 0.4+ built with Cadnip foreign parsers
   (official release tarball with bundled OSDI 0.5 `openvaf-r` in
   `.github/workflows/ci.yml`).
2. One shared `examples/pdk/ihp_sg13g2/osdi/` compiled with VACASK 0.4's
   `openvaf-r` (OSDI 0.5) works for **both** `ngspice-47` and `vacask 0.4`.
3. Corners: `tt.sim`/`ss.sim`/`ff.sim`/`mc.sim` (regenerate IHP corners with
   `examples/pdk/ihp_sg13g2/scripts/gen_vacask_corners.py`).
4. Portable `.cir` benches run via `circuit.cir` + `include "circuit.cir" lang=ngspice`;
   native `.sim` benches auto-route to `vacask`; Spectre `.scs` benches stay
   `not_evaluated` under `--sim vacask`.
5. Tests: `nox -s vacask` (adapter + all 6 examples, incl. CADNIP-free
   `vacask_native`) and `nox -s examples_vacask`.

## Core rules

1. **Zero AI tokens in the execution loop.** AI only drafts `spec.py` /
   `measures.py` / TBs or reads reports to propose edits.
2. **Pure-Python verification:** `spec.py` (`Spec`, `spec.check`) + linear
   `@measure` functions in `measures.py` (or `averif.lib`). No specs in TOML/YAML.
3. **Config TOML; benches native SPICE/VACASK/Spectre.** Flat `design.toml` **or**
   `designs/<name>/design.toml` (not both).
4. **Identifier-only `{name}` substitution** — no Jinja2 on netlists.
5. **Simulator syntax only in** `src/averif/sim/<simulator>.py`.
6. **Result contract:** `plan.json`, `plan.md`, `events.jsonl`, `timing.md`,
   `results.parquet`, `scorecard.yaml`, `scorecard.md`, `devices.md` (+ `assets/`). No
   `results.csv` / `scorecard.json`.
7. **Honest statuses:** missing/broken → `"not_evaluated"`. Every custom
   measure: LaTeX docstring, `run.mark_*`, `SyntheticContext` unit test.
