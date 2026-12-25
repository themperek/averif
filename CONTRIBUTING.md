# Contributing

This file is for people changing averif itself. Using averif on a circuit
starts at the [README](README.md) and [`docs/user_guide.md`](docs/user_guide.md).

## Layout

| Path | What it is |
| :--- | :--- |
| `src/averif/` | The framework. Simulator syntax lives only in `src/averif/sim/` |
| `docs/architecture.md` | Contracts: files, scorecard, CLI |
| `docs/user_guide.md`, `docs/measures.md` | For people running a verification |
| `AGENTS.md` | Rules for an agent editing this repository |
| `examples/` | IHP SG13G2 projects and the PDK subset |
| `src/averif/templates/` | What `averif init` copies |

## Setup

```bash
./venv/bin/python -m pip install -e ".[dev]"
./venv/bin/python -m nox               # everything except Spectre (CI default)
./venv/bin/python -m nox -s unit        # simulator-free tests only
./venv/bin/python -m nox -s all         # everything incl. Spectre (opt-in, needs a license)
```

A local Miniforge env in `./venv` is fine: install the project there with
`python -m pip install -e ".[dev]"`. `.[dev]` adds pytest and nox. Nox is
only a task runner over pytest markers — sessions reuse `./venv`
(`venv_backend="none"`), they do not create per-session venvs. Simulator
binaries come from `PATH`.

| Session | Runs |
| :--- | :--- |
| `nox` / `nox -s ci` (default) | unit + ngspice + examples on ngspice |
| `nox -s unit` | synthetic/fake/planner/deck tests, no simulator needed |
| `nox -s ngspice` | all live ngspice tests |
| `nox -s vacask` | all live VACASK tests (native `.sim` + `.cir` when Cadnip is present) |
| `nox -s examples_ngspice` | smoke-run every ngspice example |
| `nox -s examples_vacask` | smoke-run every VACASK example (incl. CADNIP-free `vacask_native`) |
| `nox -s examples_spectre` | smoke-run every Spectre example (opt-in) |
| `nox -s spectre` | all live Spectre tests + correlations (opt-in) |
| `nox -s all` | everything across all available engines in one invocation (opt-in for Spectre) |

GitHub Actions (`.github/workflows/ci.yml`) runs `python3 -m nox -s ci vacask`.
Spectre never runs by default: `spectre`-marked tests are skip-marked unless
`--with-spectre` / `AVERIF_WITH_SPECTRE=1` is given (see
`tests/conftest.py`), so plain `pytest` cannot burn a license either. The
ngspice sessions preflight `ngspice` on `PATH` and the compiled IHP OSDI
(locally built, gitignored — see `examples/pdk/ihp_sg13g2/README.md`) and
fail loudly instead of silently skipping; VACASK sessions warn and skip
`.cir` / IHP cases cleanly when Cadnip or OSDI is absent while still running
native `.sim` tests.

The public image [iic-osic-tools](https://github.com/iic-jku/iic-osic-tools)
provides ngspice and `openvaf-r` (for example on Rocky Linux).

## Checks

`averif doctor` should stay accurate when a tool check is added. A new
`averif.lib` measure needs a LaTeX docstring, a mark, and a `SyntheticContext`
test. A new template needs a plan test, and an ngspice-marked run when the
circuit is meant to simulate.

Do not treat a fake-engine scorecard as a circuit result. The bundled
examples opt in with `[simulator.fake] model`. New examples use ngspice.
