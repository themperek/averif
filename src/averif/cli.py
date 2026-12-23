"""Command-line entry point for averif."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from averif.compare import compare_scorecards
from averif.config import load_project_config
from averif.design import list_designs, load_design
from averif.doctor import collect_checks, doctor_exit, format_doctor
from averif.devices import write_devices
from averif.errors import AverifError, PlanError
from averif.executor.events import count_events
from averif.explore import format_report, save_plot, simulate
from averif.guide import (
    GUIDE_TOPICS,
    SKILL_TARGETS,
    format_lib_table,
    install_skill,
    packaged_skill_path,
    render_guide,
)
from averif.init import TEMPLATES, init_project
from averif.labels import (
    apply_run_labels,
    describe_label,
    get_label,
    list_labels,
    rename_invocation_for_keep,
    set_label,
    validate_label,
)
from averif.planner import LoadedProject, write_plan_files
from averif.figures import render_figures
from averif.publish import publish_invocation
from averif.report import (
    attach_figures,
    attach_schematics,
    load_scorecard,
    scorecard_engine,
    write_scorecard,
)
from averif.runner import (
    Engine,
    find_project,
    git_provenance,
    new_invocation,
    resolve_invocation,
)
from averif.schematic import render_rnl_schematics
from averif.sim import available_simulators
from averif.store.runs import RunStore
from averif.waves import collect_check_waves, format_check_waves
from averif.why import explain_check


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._subparsers_map: dict[str, argparse.ArgumentParser] = {}
        self._active_cmd: str | None = None

    def error(self, message: str) -> None:
        target = self._subparsers_map.get(self._active_cmd or "")
        if target is not None:
            target.print_usage(sys.stderr)
            print(f"error: {message}", file=sys.stderr)
            print(f"hint: run '{self.prog} {self._active_cmd} --help' for all options", file=sys.stderr)
        else:
            self.print_usage(sys.stderr)
            print(f"error: {message}", file=sys.stderr)
        raise SystemExit(3)


def _command(
    sub,
    name: str,
    summary: str,
    detail: str | None = None,
    *,
    registry: dict[str, argparse.ArgumentParser] | None = None,
) -> argparse.ArgumentParser:
    """Register a subcommand.

    ``summary`` is the one-liner in ``averif --help``. ``detail`` is the text
    printed by ``averif <name> --help``.
    """
    cmd_parser = sub.add_parser(name, help=summary, description=detail or summary)
    if registry is not None:
        registry[name] = cmd_parser
    return cmd_parser


def _add_design_arg(parser: argparse.ArgumentParser) -> None:
    """Accept a design either positionally (`averif sim ota_5t`) or as `--design/-d`."""
    parser.add_argument("design", nargs="?", default=None, help="Design name (optional with one design)")
    parser.add_argument(
        "-d",
        "--design",
        dest="design_opt",
        default=None,
        metavar="DESIGN",
        help="Design name (same as the positional design argument)",
    )


def _resolve_design_arg(args: argparse.Namespace) -> str | None:
    pos = getattr(args, "design", None)
    opt = getattr(args, "design_opt", None)
    if pos and opt and pos != opt:
        raise PlanError(f"design specified twice with different values: {pos!r} vs --design {opt!r}")
    return opt or pos


def build_parser() -> _Parser:
    """Build the full `averif` CLI argument parser (single source of truth for CLI + docs)."""
    parser = _Parser(
        prog="averif",
        description=(
            "Deterministic analog verification: plan checks, simulate, measure, and write a scorecard. "
            "Run `averif guide` for the full reference or `averif skill install --target <tool>` for the AI Agent Skill."
        ),
    )
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def command(name: str, summary: str, detail: str | None = None) -> argparse.ArgumentParser:
        return _command(sub, name, summary, detail, registry=parser._subparsers_map)

    list_cmd = command(
        "list",
        "Print designs, checks, measures, analyses, testbenches, or labels",
        "Print one table for the project in the current directory (or `averif list lib` anywhere for built-in measures).",
    )
    list_cmd.add_argument(
        "what",
        nargs="?",
        default="designs",
        choices=["designs", "checks", "measures", "analyses", "testbenches", "labels", "lib"],
        help="What to list (default: designs; use `lib` for built-in averif.lib measures)",
    )
    list_cmd.set_defaults(func=cmd_list)

    guide = command(
        "guide",
        "Print the bundled reference guide and live averif.lib catalog (for humans and LLMs)",
        "Print the bundled averif reference (SKILL.md, live CLI, project layout, and live Python/lib API). Works from any directory.",
    )
    guide.add_argument(
        "topic",
        nargs="?",
        default="overview",
        choices=list(GUIDE_TOPICS),
        help="Guide section to print (default: overview; use `all` for everything, `cli` or `api` for live reference)",
    )
    guide.set_defaults(func=cmd_guide)

    skill = command(
        "skill",
        "Install or locate the packaged averif Agent Skill (SKILL.md)",
        "Install the packaged averif Agent Skill (`SKILL.md` + generated `references/`) into an agent directory. Subcommands: install, path.",
    )
    skill_sub = skill.add_subparsers(dest="skill_cmd", required=True, metavar="SKILL_COMMAND")
    skill_install = skill_sub.add_parser(
        "install",
        help="Install the packaged averif Agent Skill into an agent skills directory or custom path",
        description="Install `SKILL.md` and freshly generated `references/` for AI coding assistants. Requires --target or --dest.",
    )
    skill_install.add_argument(
        "--target",
        default=None,
        choices=list(SKILL_TARGETS),
        help="Agent directory layout: agents (.agents/skills), claude, codex, or cursor (no default; pass --target or --dest)",
    )
    skill_install.add_argument(
        "--user",
        action="store_true",
        help="Install under the user's home directory instead of the current project",
    )
    skill_install.add_argument(
        "--dest",
        default=None,
        metavar="PATH",
        help="Explicit destination directory (overrides --target and --user)",
    )
    skill_install.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing installed skill directory",
    )
    skill_install.set_defaults(func=cmd_skill_install)

    skill_path = skill_sub.add_parser(
        "path",
        help="Print the path to the packaged averif Agent Skill inside site-packages",
    )
    skill_path.set_defaults(func=cmd_skill_path)

    init = command(
        "init",
        "Create a starter project that runs on ngspice with no PDK",
        "Copy a template into a new directory. rc is an RC low-pass. "
        "ota is a level-1 MOS amplifier, not a foundry design.",
    )
    init.add_argument("name", help="Directory to create")
    init.add_argument(
        "--template",
        default="rc",
        choices=list(TEMPLATES),
        help="Starter circuit (default: rc)",
    )
    init.set_defaults(func=cmd_init)

    doctor = command(
        "doctor",
        "Check ngspice, Spectre, rnl, matplotlib, and compiled OSDI models",
        "Print one line per tool and the command that fixes a gap. "
        "Missing ngspice or matplotlib is a failure. Spectre, rnl, and OSDI are warnings.",
    )
    doctor.set_defaults(func=cmd_doctor)

    plan = command(
        "plan",
        "Expand checks into a plan without simulating",
        "Expand spec.py into conditions, trace each measure, deduplicate simulations, "
        "and write plan.json and plan.md. Does not run a simulator.",
    )
    _add_common(plan)
    plan.set_defaults(func=cmd_plan)

    run = command(
        "run",
        "Simulate, measure, and write scorecard.md",
        "Plan, simulate, measure, and write scorecard.md, scorecard.yaml, and results.parquet. "
        "A written scorecard retargets the latest label.",
    )
    _add_common(run)
    run.add_argument(
        "--sim",
        "--simulator",
        dest="sim",
        default=None,
        choices=list(available_simulators()),
        help="Engine (default: project.toml [simulator].default)",
    )
    run.add_argument("--as", dest="as_label", default=None, help="Also set this label after the run")
    run.add_argument(
        "--force",
        action="store_true",
        help="Retarget --as when that label already points at another invocation",
    )
    run.set_defaults(func=cmd_run)

    sim = command(
        "sim",
        "Render one analysis, run it, and print the waves or operating point",
        "Render one analysis with the same deck a check would use, run it, and print the "
        "operating point or a short wave summary. Does not plan checks or write a scorecard, "
        "and does not retarget the latest label.",
    )
    _add_design_arg(sim)
    sim.add_argument("-a", "--analysis", required=True, help="Analysis name from design.toml [analyses]")
    sim.add_argument("--corner", default=None, help="Corner name (default: first [corners].default)")
    sim.add_argument("--set", action="append", default=None, dest="sets", help="Parameter override k=v")
    sim.add_argument(
        "--save",
        default=None,
        help="Nets or roles to keep, comma-separated (default: [simulation] save, or every node)",
    )
    sim.add_argument(
        "--mc",
        type=int,
        default=None,
        help="One Monte Carlo sample index (firstrun), not a sample count",
    )
    sim.add_argument(
        "--sim",
        "--simulator",
        dest="simulator",
        default=None,
        choices=list(available_simulators()),
        help="Engine (default: project.toml [simulator].default)",
    )
    sim.add_argument(
        "--devices",
        action="store_true",
        help="Also print the MOS operating-point table (Id, Vov, Vds-Vdsat, gm/Id, region)",
    )
    sim.add_argument(
        "--plot",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="Save a waveform PNG (default: <work_dir>/plot.png) and print its path",
    )
    sim.set_defaults(func=cmd_sim)

    sweep = command(
        "sweep",
        "Sweep design parameters and write a sensitivity table",
        "Run a check subset across a design-parameter grid and write the sensitivity table in scorecard.md.",
    )
    _add_common(sweep)
    sweep.add_argument(
        "--vary",
        action="append",
        default=None,
        help="Parameter grid: name=start:stop:count or name=v1,v2,… (repeatable)",
    )
    sweep.add_argument(
        "--sim",
        "--simulator",
        dest="sim",
        default=None,
        choices=list(available_simulators()),
        help="Engine (default: project.toml [simulator].default)",
    )
    sweep.add_argument("--as", dest="as_label", default=None, help="Also set this label after the sweep")
    sweep.add_argument(
        "--force",
        action="store_true",
        help="Retarget --as when that label already points at another invocation",
    )
    sweep.set_defaults(func=cmd_sweep)

    check = command(
        "check",
        "Recompute measures from cached waveforms",
        "Recompute measures and the scorecard from waveforms already stored for one invocation. "
        "Does not start new simulations.",
    )
    check.add_argument(
        "invocation",
        nargs="?",
        default=None,
        help="Invocation path, directory name, or label to remeasure (default: latest)",
    )
    check.add_argument(
        "--from",
        dest="from_inv",
        default=None,
        metavar="INVOCATION",
        help="Invocation path, directory name, or label to remeasure (same as positional)",
    )
    check.set_defaults(func=cmd_check)

    status = command(
        "status",
        "Show live progress.txt for an invocation (default: latest)",
    )
    status.add_argument("invocation", nargs="?", default=None, help="Invocation path/name/label (default: latest)")
    status.set_defaults(func=cmd_status)

    show = command(
        "show",
        "Print scorecard.md for an invocation (default: latest)",
        "Print the rendered scorecard.md of an invocation (default: latest), or its path with --path.",
    )
    show.add_argument("invocation", nargs="?", default=None, help="Invocation path/name/label (default: latest)")
    show.add_argument(
        "--path",
        action="store_true",
        help="Print only the path to scorecard.md instead of its contents",
    )
    show.set_defaults(func=cmd_show)

    why = command(
        "why",
        "Show failing conditions, a short reason, and the sim log for one check",
    )
    why.add_argument("check", help="Check id (e.g. C1)")
    why.add_argument(
        "invocation",
        nargs="?",
        default=None,
        help="Invocation path/name/label (default: latest)",
    )
    why.set_defaults(func=cmd_why)

    waves = command(
        "waves",
        "Resolve work dirs and raw/PSF waveform paths for one check (including cache hits)",
        "Resolve simulation work directories and raw/PSF waveform files for a check from an "
        "invocation (default: latest), following the store index when runs were served from cache.",
    )
    waves.add_argument("check", help="Check id (e.g. C1)")
    waves.add_argument(
        "invocation",
        nargs="?",
        default=None,
        help="Invocation path/name/label (default: latest)",
    )
    waves.add_argument("--corner", default=None, help="Filter to one corner")
    waves.add_argument("--mc", type=int, default=None, help="Filter to one Monte Carlo sample index")
    waves.add_argument(
        "--raw",
        action="store_true",
        help="Print only the resolved primary raw/PSF waveform file path(s), one per line",
    )
    waves.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Emit machine-readable JSON records",
    )
    waves.set_defaults(func=cmd_waves)

    report = command(
        "report",
        "Regenerate scorecard.md and assets/ for an invocation",
        "Regenerate scorecard.md, waveform assets, and devices.md for an existing invocation. Does not simulate.",
    )
    report.add_argument(
        "invocation",
        nargs="?",
        default=None,
        help="Invocation path, directory name, or label (default: latest)",
    )
    report.set_defaults(func=cmd_report)

    keep = command(
        "keep",
        "Pin an invocation under a named label and postfix its directory (defaults to latest)",
    )
    keep.add_argument("invocation", nargs="?", default=None, help="Invocation path/name/label (default: latest)")
    keep.add_argument("--as", dest="as_label", required=True, help="Label name (e.g. v3, ngspice_mc100)")
    keep.add_argument(
        "--force",
        action="store_true",
        help="Retarget --as when that label already points at another invocation",
    )
    keep.set_defaults(func=cmd_keep)

    compare = command(
        "compare",
        "Compare two or more scorecards and write compare.md under the last",
        "Diff scorecards. The first invocation is the baseline. Writes compare.md under the last one.",
    )
    compare.add_argument(
        "invocations",
        nargs="+",
        help="Two or more invocation paths/names/labels (first is the baseline)",
    )
    compare.set_defaults(func=cmd_compare)

    publish = command(
        "publish",
        "Copy scorecard.md and assets/ into reports/",
        "Copy scorecard.md, scorecard.yaml, and assets/ into a directory you can commit.",
    )
    publish.add_argument(
        "invocation",
        nargs="?",
        default=None,
        help="Invocation path, directory name, or label (default: latest)",
    )
    publish.add_argument(
        "reports",
        nargs="?",
        default="reports",
        help="Destination directory (default: reports/)",
    )
    publish.set_defaults(func=cmd_publish)

    cache = command(
        "cache",
        "Manage the local waveform cache",
        "Prune waveform caches under store/. Subcommands: gc.",
    )
    cache_sub = cache.add_subparsers(dest="cache_cmd", required=True, metavar="CACHE_COMMAND")
    gc = cache_sub.add_parser(
        "gc",
        help="Prune old waves/*/raw/ waveform caches and Spectre ahdlSimDB trees",
        description="Delete raw/ caches and ahdlSimDB trees that no invocation newer than --keep-days still references.",
    )
    gc.add_argument("--keep-days", type=int, default=30, help="Keep raw/ referenced by invocations newer than this")
    gc.set_defaults(func=cmd_cache_gc)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] in parser._subparsers_map:
        parser._active_cmd = raw_argv[0]
    args = parser.parse_args(raw_argv)
    try:
        return int(args.func(args))
    except AverifError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


def _add_common(parser: argparse.ArgumentParser) -> None:
    _add_design_arg(parser)
    parser.add_argument("--only", default=None, help="Comma-separated check ids")
    parser.add_argument("--tags", default=None, help="Comma-separated check tags (any match)")
    parser.add_argument(
        "--profile",
        default=None,
        help="Check subset profile: smoke | opt | signoff (filter only; not enforced)",
    )
    parser.add_argument(
        "--corner",
        default=None,
        help="Run only this corner (default: each check's corners, else [corners].default)",
    )
    parser.add_argument(
        "--set",
        action="append",
        default=None,
        dest="sets",
        metavar="K=V",
        help="Parameter override k=v (repeatable). The name must exist in design.toml [parameters]",
    )


def _parse_sets_cli(items: list[str] | None) -> dict[str, str]:
    sets: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise PlanError(f"--set expects k=v, got {item!r}")
        key, value = item.split("=", 1)
        sets[key] = value
    return sets


def _store_for_cwd() -> Path:
    return load_project_config(Path.cwd()).store_path


def _filters(
    args: argparse.Namespace,
) -> tuple[list[str] | None, list[str] | None, str | None, dict[str, str]]:
    only = [item.strip() for item in args.only.split(",") if item.strip()] if args.only else None
    tags = [item.strip() for item in args.tags.split(",") if item.strip()] if getattr(args, "tags", None) else None
    profile = getattr(args, "profile", None)
    return only, tags, profile, _parse_sets_cli(args.sets)


def cmd_doctor(_args: argparse.Namespace) -> int:
    checks = collect_checks()
    print(format_doctor(checks))
    return doctor_exit(checks)


def cmd_init(args: argparse.Namespace) -> int:
    dest = init_project(Path(args.name), args.template)
    print(f"created {dest} ({args.template})")
    print(f"cd {dest} && averif run")
    return 0


def cmd_guide(args: argparse.Namespace) -> int:
    text = render_guide(args.topic)
    sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return 0


def cmd_skill_install(args: argparse.Namespace) -> int:
    dest = install_skill(
        args.target,
        user=bool(args.user),
        dest=Path(args.dest) if args.dest else None,
        force=bool(args.force),
    )
    print(f"installed averif skill -> {dest}")
    return 0


def cmd_skill_path(_args: argparse.Namespace) -> int:
    print(packaged_skill_path())
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    if args.what == "lib":
        print(format_lib_table())
        return 0
    loaded = LoadedProject(Path.cwd())
    if args.what == "labels":
        rows = list_labels(loaded.config.store_path)
        if not rows:
            print("(no labels)")
        for label, inv in rows:
            print(f"{label}\t{inv}\t{describe_label(loaded.config.store_path, inv)}")
        return 0
    if args.what == "designs":
        for name, _path, based_on in list_designs(loaded.root):
            if based_on:
                print(f"{name}\tbased_on={based_on}")
            else:
                print(name)
        return 0
    if args.what == "checks":
        for check in loaded.spec.checks:
            print(f"{check.id}\t{check.measure_name}\t{check.text}")
        return 0
    if args.what == "measures":
        seen = []
        for check in loaded.spec.checks:
            if check.measure_name not in seen:
                seen.append(check.measure_name)
                print(check.measure_name)
        return 0
    designs = list_designs(loaded.root)
    for design_name, _, _ in designs:
        design = load_design(loaded.root, design_name)
        prefix = f"{design.name}\t" if len(designs) > 1 else ""
        if args.what == "analyses":
            for name, bench in design.analyses.items():
                print(f"{prefix}{name}\t{bench}")
        elif args.what == "testbenches":
            for name, path in design.testbenches.items():
                print(f"{prefix}{name}\t{path.name}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    loaded = LoadedProject(Path.cwd())
    only, tags, profile, sets = _filters(args)
    plan = loaded.plan(
        _resolve_design_arg(args),
        only=only,
        tags=tags,
        profile=profile,
        corner=args.corner,
        sets=sets,
    )
    commit, dirty = git_provenance(loaded.root)
    name, directory = new_invocation(loaded.config.store_path, plan.design.name, "plan")
    write_plan_files(plan, directory, name, git_commit=commit, git_dirty=dirty)
    print(directory)
    for check_id in plan.check_ids:
        points = len(plan.conditions[check_id])
        print(f"{check_id:6} {plan.simulator_for(check_id):10} {points} points")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    loaded = LoadedProject(Path.cwd())
    only, tags, profile, sets = _filters(args)
    plan = loaded.plan(
        _resolve_design_arg(args),
        only=only,
        tags=tags,
        profile=profile,
        corner=args.corner,
        sets=sets,
    )
    name, directory = new_invocation(loaded.config.store_path, plan.design.name, "run")
    engine = Engine(plan, directory, simulate=True, engine_name=args.sim or loaded.config.simulator_default)
    code = engine.execute()
    # Always retarget latest/current when a scorecard was written.
    for label, inv_name in apply_run_labels(
        loaded.config.store_path, directory, as_label=args.as_label, force=bool(args.force)
    ):
        print(f"label {label} -> {inv_name}")
    return code


def cmd_sim(args: argparse.Namespace) -> int:
    sets = _parse_sets_cli(args.sets)
    save = [part.strip() for part in args.save.split(",") if part.strip()] if args.save else None
    result = simulate(
        args.analysis,
        design=_resolve_design_arg(args),
        corner=args.corner,
        params=sets or None,
        save=save,
        simulator=args.simulator,
        mc=args.mc,
    )
    print(format_report(result, root=Path.cwd(), show_devices=bool(args.devices)))
    if args.plot is not None:
        dest = Path(args.plot) if args.plot else None
        saved = save_plot(result, dest)
        print(f"plot  {saved}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    store = _store_for_cwd()
    target = args.invocation or "latest"
    invocation = resolve_invocation(target, store=store)
    scorecard = invocation / "scorecard.md"
    if not scorecard.is_file():
        raise PlanError(f"no scorecard.md under {invocation}")
    if args.path:
        print(scorecard)
        return 0
    text = scorecard.read_text(encoding="utf-8")
    sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    store = _store_for_cwd()
    target = args.invocation or "latest"
    invocation = resolve_invocation(target, store=store)
    progress = invocation / "progress.txt"
    if not progress.is_file():
        print(f"no progress.txt under {invocation}", file=sys.stderr)
        return 1
    text = progress.read_text(encoding="utf-8")
    sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return 0


def cmd_why(args: argparse.Namespace) -> int:
    store = _store_for_cwd()
    target = args.invocation or "latest"
    invocation = resolve_invocation(target, store=store)
    text = explain_check(invocation, args.check, store_path=store)
    print(text)
    return 0


def cmd_waves(args: argparse.Namespace) -> int:
    store = _store_for_cwd()
    target = args.invocation or "latest"
    invocation = resolve_invocation(target, store=store)
    entries = collect_check_waves(
        invocation,
        args.check,
        store_path=store,
        corner=args.corner,
        mc=args.mc,
    )
    print(
        format_check_waves(
            invocation,
            args.check,
            entries,
            raw_only=bool(args.raw),
            as_json=bool(args.as_json),
        )
    )
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    pos = getattr(args, "invocation", None)
    opt = getattr(args, "from_inv", None)
    if pos and opt and pos != opt:
        raise PlanError(f"invocation specified twice with different values: {pos!r} vs --from {opt!r}")
    target = opt or pos or "latest"
    invocation = resolve_invocation(target, store=_store_for_cwd())
    if not (invocation / "plan.json").is_file():
        raise PlanError(f"{invocation} has no plan.json")
    root = find_project(invocation)
    loaded = LoadedProject(root)
    document = json.loads((invocation / "plan.json").read_text(encoding="utf-8"))
    raw_checks = document.get("checks") or []
    if raw_checks and isinstance(raw_checks[0], str):
        only = [str(item) for item in raw_checks]
    else:
        only = [str(item.get("id")) for item in raw_checks if isinstance(item, dict) and item.get("id")]
    plan = loaded.plan(document["design"], only=only or None)
    before = count_events(invocation / "events.jsonl", "started")
    engine_name = "fake"
    score = invocation / "scorecard.yaml"
    if score.is_file():
        try:
            engine_name = scorecard_engine(load_scorecard(invocation))
        except Exception:
            engine_name = "fake"
    engine = Engine(plan, invocation, simulate=False, engine_name=engine_name)
    code = engine.execute()
    after = count_events(invocation / "events.jsonl", "started")
    if after != before:
        raise PlanError(f"check --from simulated {after - before} new runs")
    return code


def cmd_report(args: argparse.Namespace) -> int:
    invocation = resolve_invocation(args.invocation or "latest", store=_store_for_cwd())
    document = load_scorecard(invocation)
    root = find_project(invocation)
    loaded = LoadedProject(root)
    only = [str(item.get("id")) for item in document.get("checks") or [] if item.get("id")]
    design_name = str((document.get("design") or {}).get("name") or "")
    plan = loaded.plan(design_name, only=only or None)
    artifacts = render_figures(
        invocation,
        checks=plan.checks,
        summarized=document.get("checks"),
        results_path=invocation / "results.parquet",
        store_path=loaded.config.store_path,
        engine_name=scorecard_engine(document),
    )
    document = attach_figures(document, artifacts)
    schematics = render_rnl_schematics(plan.design.netlist, invocation / "assets")
    document = attach_schematics(document, schematics)
    write_scorecard(invocation, document)
    parameters = (document.get("design") or {}).get("parameters") or {}
    write_devices(
        invocation,
        plan.design.netlist,
        {str(key): float(value) for key, value in parameters.items()},
        design_name=plan.design.name,
    )
    print(invocation / "scorecard.md")
    return 0


def cmd_keep(args: argparse.Namespace) -> int:
    store = _store_for_cwd()
    label = validate_label(args.as_label)
    if args.invocation:
        invocation = resolve_invocation(args.invocation, store=store)
    else:
        invocation = get_label(store, "latest")
        if invocation is None:
            raise PlanError("no latest label yet; pass an invocation or run first")
    # Postfix the invocation directory so kept runs stand out under store/invocations/.
    renamed = rename_invocation_for_keep(store, invocation, label, force=bool(args.force))
    print(f"label {label} -> {renamed.name}")
    return 0


def cmd_sweep(args: argparse.Namespace) -> int:
    from averif.sweep import run_sweep

    loaded = LoadedProject(Path.cwd())
    only, tags, profile, sets = _filters(args)
    if not args.vary:
        raise PlanError("averif sweep requires at least one --vary")
    directory, code = run_sweep(
        loaded,
        _resolve_design_arg(args),
        varies=list(args.vary),
        only=only,
        tags=tags,
        profile=profile,
        corner=args.corner,
        sets=sets,
        sim=args.sim or loaded.config.simulator_default,
        as_label=args.as_label,
        force=bool(args.force),
    )
    print(directory)
    return code


def cmd_compare(args: argparse.Namespace) -> int:
    store = _store_for_cwd()
    if len(args.invocations) < 2:
        raise PlanError("compare needs at least two invocations")
    paths = [resolve_invocation(item, store=store) for item in args.invocations]
    report, code = compare_scorecards(*paths, write=True)
    print(report)
    compare_path = paths[-1] / "compare.md"
    if compare_path.is_file():
        print(compare_path)
    return code


def cmd_publish(args: argparse.Namespace) -> int:
    cfg = load_project_config(Path.cwd())
    store = cfg.store_path
    target = args.invocation or "latest"
    invocation = resolve_invocation(target, store=store)
    reports = Path(args.reports)
    if not reports.is_absolute():
        reports = cfg.root / reports
    # Prefer publishing under the label name when the arg was a label (except generic "latest").
    name = target if (target != "latest" and _is_label_arg(store, target)) else invocation.name
    dest = publish_invocation(invocation, reports, name=name)
    print(dest)
    return 0


def cmd_cache_gc(args: argparse.Namespace) -> int:
    store = RunStore(_store_for_cwd())
    removed, kept, ahdl = store.gc_raw_keep_days(keep_days=args.keep_days)
    print(
        f"removed {removed} raw/ dirs, {ahdl} ahdlSimDB dirs "
        f"(kept {kept} hashes referenced by invocations ≤ {args.keep_days}d)"
    )
    return 0


def _is_label_arg(store: Path, text: str) -> bool:
    path = Path(text)
    if path.is_dir() or (Path.cwd() / text).is_dir():
        return False
    return get_label(store, text) is not None


if __name__ == "__main__":
    raise SystemExit(main())
