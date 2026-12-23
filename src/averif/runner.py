"""Evaluator for `averif run` and `averif check --from` (parallel DAG + slots)."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np

from averif.devices import write_devices
from averif.executor.events import EventLog, count_events
from averif.executor.progress import ProgressTracker
from averif.executor.scheduler import run_scheduler
from averif.executor.license import LicenseCheck
from averif.executor.sim_runner import SimExecutor, SingleFlight
from averif.executor.slots import SlotPool
from averif.executor.timing import round_s, write_timing_summary
from averif.figures import render_figures
from averif.measure import Context, DependencyNotReady, Invalid, Run
from averif.planner import (
    Condition,
    Plan,
    call_kwargs,
    dependency_condition,
    write_plan_files,
)
from averif.reasons import short_reason
from averif.report import attach_figures, attach_schematics, build_scorecard, write_scorecard
from averif.schematic import render_rnl_schematics
from averif.sim import create_adapter
from averif.sim.base import SimRequest
from averif.spec import measure_name
from averif.store.invocations import (
    design_hash,
    find_project,
    git_provenance,
    measure_hash,
    new_invocation,
    resolve_invocation,
)
from averif.store.runs import RunStore, infer_store_root
from averif.store.table import write_results
from averif.store.wave_links import wave_leaf
from averif.units import parse_number


class Engine:
    """Run every planned condition through any registered simulator or waveform cache."""

    def __init__(
        self,
        plan: Plan,
        directory: Path,
        *,
        simulate: bool,
        engine_name: str = "fake",
        write_outputs: bool = True,
        store: RunStore | None = None,
        slots: SlotPool | None = None,
        events: EventLog | None = None,
        progress: ProgressTracker | None = None,
        sim_executor: SimExecutor | None = None,
    ):
        self.plan = plan
        self.directory = Path(directory)
        self.simulate = simulate
        self.engine_name = engine_name
        self.write_outputs_flag = write_outputs
        self.write_outputs_enabled = write_outputs
        self.cache: dict[tuple, dict[str, Any]] = {}
        self._rows_by_check: dict[tuple, dict[str, Any]] = {}
        self.rows: list[dict[str, Any]] = []
        self.wave_dir = self.directory / "waves"
        self.wave_dir.mkdir(parents=True, exist_ok=True)
        store_root = infer_store_root(self.directory) or plan.project.store_path
        self.store = store if store is not None else RunStore(store_root)
        self.slots = slots if slots is not None else SlotPool(plan.project.slots_dir, plan.project.max_jobs)
        self.progress = (
            progress
            if progress is not None
            else ProgressTracker(
                self.directory,
                invocation=self.directory.name,
                max_jobs=self.slots.max_jobs,
                slots_in_use=lambda: self.slots.in_use,
                echo=simulate,
            )
        )
        self.events = events if events is not None else EventLog(self.directory / "events.jsonl", progress=self.progress)
        self.events_path = self.events.path
        self._lock = threading.RLock()
        self._eval_flight: SingleFlight[tuple, dict[str, Any]] = SingleFlight()
        self.adapter = create_adapter(engine_name, plan.project, store_root=self.store.root)
        self.sim_executor = (
            sim_executor
            if sim_executor is not None
            else SimExecutor(
                adapter=self.adapter,
                store=self.store,
                slots=self.slots,
                license_check=LicenseCheck.for_simulator(plan.project, self.adapter.name),
                events=self.events,
                simulate=simulate,
            )
        )
        self._invocation_t0: float | None = None
        self._invocation_started_at: str = ""
        self.wall_s: float | None = None
        self.sensitivity: list[dict[str, Any]] | None = None

    def begin_invocation(self) -> None:
        """Mark wall-clock start; safe to call once per Engine.execute path."""
        if self._invocation_t0 is not None:
            return
        self._invocation_t0 = time.perf_counter()
        record = self.events.emit("invocation_started")
        self._invocation_started_at = str(record.get("ts") or "")

    def finish_invocation(self) -> float:
        """Emit invocation_finished and return wall duration in seconds."""
        started = self._invocation_t0 if self._invocation_t0 is not None else time.perf_counter()
        duration = round_s(time.perf_counter() - started)
        self.wall_s = duration
        self.events.emit("invocation_finished", duration_s=duration)
        return duration

    def execute(self) -> int:
        if self.simulate and hasattr(self.adapter, "preflight"):
            self.adapter.preflight()
        self.begin_invocation()
        self.progress.set_phase("running")
        return run_scheduler(self)

    def evaluate(self, fn: Callable, cond: Condition, static: dict, check_id: str) -> dict[str, Any]:
        key = cond.key(fn, static)

        def _cached() -> dict[str, Any] | None:
            with self._lock:
                return self.cache.get(key)

        def _record(result: dict[str, Any]) -> dict[str, Any]:
            # Share the measurement, but grade each check (or internal dependency) once.
            row_key = (key, check_id)
            with self._lock:
                if row_key not in self._rows_by_check:
                    row = {**result, **_condition_fields(check_id, cond)}
                    self._rows_by_check[row_key] = row
                    self.rows.append(row)
                return self._rows_by_check[row_key]

        state, token = self._eval_flight.claim(key, _cached)
        if state == "hit":
            assert isinstance(token, dict)
            return _record(token)
        if state == "wait":
            assert isinstance(token, threading.Event)
            token.wait()
            found = _cached()
            if found is None:
                raise DependencyNotReady(f"{measure_name(fn)} failed in parallel peer")
            return _record(found)

        try:
            result = self._evaluate_body(fn, cond, static, check_id)
            with self._lock:
                self.cache[key] = result
            return _record(result)
        finally:
            self._eval_flight.release(key)

    def record_missing_conditions(self) -> None:
        """After workers stop, account for every planned point before grading."""
        # Match the exact row recorded for each key, not just the number of rows.
        present = {id(row) for row in self.rows}
        for check in self.plan.checks:
            for cond in self.plan.conditions[check.id]:
                key = cond.key(check.measure, check.args)
                row = self._rows_by_check.get((key, check.id))
                if row is not None and id(row) in present and row["check"] == check.id:
                    present.remove(id(row))
                    continue
                self.rows.append({
                    **_condition_fields(check.id, cond),
                    "measure": measure_name(check.measure),
                    "measure_hash": measure_hash(check.measure),
                    "unit": getattr(check.measure, "unit", ""),
                    "simulator": self.engine_name,
                    "status": "not_evaluated",
                    "reason": "Missing result for planned condition",
                    "value": None,
                    "sims": [],
                    "marks": [],
                })

    def _evaluate_body(self, fn: Callable, cond: Condition, static: dict, check_id: str) -> dict[str, Any]:
        kwargs = call_kwargs(fn, static, cond.args, check_id or fn.__name__)

        def need_handler(measure_fn: Callable, overrides: dict) -> float:
            dependency = dependency_condition(self.plan.design, cond, measure_fn, overrides)
            result = self.evaluate(measure_fn, dependency, {}, "")
            if result["status"] != "ok":
                why = result["reason"] or result["status"]
                sims = [str(item) for item in (result.get("sims") or []) if item]
                for sim_hash in sims:
                    ctx._note_failed(sim_hash)
                raise DependencyNotReady(
                    f"{measure_fn.__name__} {why}",
                    sim_hash=sims[-1] if sims else None,
                )
            return float(result["value"])

        def sim_handler(analysis: str, explicit: dict, save: tuple[str, ...], tb: str | None) -> Run:
            return self._simulate(
                cond,
                analysis,
                explicit,
                save,
                check_id=check_id,
                tb=tb,
                in_search=bool(ctx._in_search),
            )

        ctx = Context(
            mode="real",
            params=cond.params,
            settings=self.plan.design.settings,
            corner=cond.corner,
            mc=cond.mc,
            design=self.plan.design,
            project=self.plan.project,
            sim_handler=sim_handler,
            need_handler=need_handler,
        )
        status = "ok"
        reason = ""
        value: float | None = None
        try:
            raw = fn(ctx, **kwargs)
        except DependencyNotReady as exc:
            status = "not_evaluated"
            reason = exc.reason
            if exc.sim_hash:
                ctx._note_failed(exc.sim_hash)
        except Exception as exc:
            status = "invalid"
            reason = str(exc)
        else:
            if isinstance(raw, Invalid):
                status = "invalid"
                reason = raw.reason
            else:
                value = float(raw)
        if reason:
            reason = short_reason(reason)
        # The scorecard Simulator column is the engine this invocation ran.
        # Plan routing (project default for .cir, spectre for .scs) stays on plan.md.
        return {
            "measure": measure_name(fn),
            "measure_hash": measure_hash(fn),
            "status": status,
            "value": value,
            "reason": reason,
            "sims": _sim_hashes(ctx),
            "marks": [mark.to_dict() for mark in ctx.marks],
            "unit": getattr(fn, "unit", ""),
            "simulator": self.engine_name,
        }

    def _simulate(
        self,
        cond: Condition,
        analysis: str,
        explicit: dict,
        save: tuple[str, ...],
        *,
        check_id: str = "",
        tb: str | None = None,
        in_search: bool = False,
    ) -> Run:
        design = self.plan.design
        project = self.plan.project
        merged = dict(cond.params)
        for key, value in explicit.items():
            merged[key] = parse_number(value)
        resolved = {token: design.resolve_role(token) for token in save}
        extras = {key: merged[key] for key in explicit if key in merged}
        use_chunk = (
            self.engine_name == "spectre"
            and cond.mc is not None
            and cond.mc_chunk_start is not None
            and cond.mc_chunk_count > 1
            and not in_search
        )
        chunk_start = cond.mc_chunk_start if use_chunk else None
        chunk_count = cond.mc_chunk_count if use_chunk else 1
        leaf = wave_leaf(
            analysis=analysis,
            corner=cond.corner,
            mc=cond.mc,
            axes=cond.axes,
            extras=extras,
            mc_chunk_start=chunk_start,
            mc_chunk_count=chunk_count,
        )
        _tb_key, tb_path = design.testbench_for(analysis, tb=tb)
        corner_file = project.corner_file(cond.corner, self.engine_name)
        request = SimRequest(
            analysis=analysis,
            testbench=tb_path,
            netlist=design.netlist,
            corner_file=corner_file,
            params=merged,
            save=save,
            resolved=resolved,
            corner=cond.corner,
            mc=cond.mc,
            mc_variations=cond.mc_variations,
            analysis_template=design.analysis_template(analysis, tb=tb),
            temperature=merged.get("temperature"),
            mc_seed=cond.mc_seed,
            mc_chunk_start=chunk_start,
            mc_chunk_count=chunk_count,
        )
        execution = self.sim_executor.execute(
            request,
            deck_dir=design.root,
            wave_dir=self.wave_dir,
            check_id=check_id,
            leaf=leaf,
        )
        return Run(execution.waves, execution.sim_hash, oppoint=execution.oppoint)

    def write_outputs(self, summarized: list[dict[str, Any]], verdict: str) -> None:
        commit, dirty = git_provenance(self.plan.project.root)
        invocation = self.directory.name
        write_plan_files(self.plan, self.directory, invocation, git_commit=commit, git_dirty=dirty)
        created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        meta = {
            "invocation": invocation,
            "design": self.plan.design.name,
            "design_hash": design_hash(self.plan),
            "git_commit": commit,
            "git_dirty": dirty,
            "created": created,
        }
        write_results(self.directory / "results.parquet", self.rows, meta)
        artifacts = render_figures(
            self.directory,
            checks=self.plan.checks,
            summarized=summarized,
            results_path=self.directory / "results.parquet",
            store_path=self.store.root,
            engine_name=self.engine_name,
        )
        schematics = render_rnl_schematics(
            self.plan.design.netlist,
            self.directory / "assets",
        )
        wall_s = self.finish_invocation()
        timing = write_timing_summary(self.directory)
        document = build_scorecard(
            invocation=invocation,
            project=self.plan.project.name,
            design_name=self.plan.design.name,
            design_hash=meta["design_hash"],
            parameters=self.plan.effective_parameters,
            summarized=summarized,
            verdict=verdict,
            engine=self.engine_name,
            git_commit=commit,
            git_dirty=dirty,
            n_simulated=count_events(self.events_path, "started"),
            wall_s=wall_s,
            started_at=self._invocation_started_at or timing.get("started_at") or "",
            finished_at=timing.get("finished_at") or "",
            filter_info=self.plan.filter or None,
            sensitivity=self.sensitivity,
        )
        document = attach_figures(document, artifacts)
        document = attach_schematics(document, schematics)
        write_scorecard(self.directory, document)
        write_devices(
            self.directory,
            self.plan.design.netlist,
            self.plan.effective_parameters,
            design_name=self.plan.design.name,
        )


def _condition_fields(check_id: str, cond: Condition) -> dict[str, Any]:
    return {
        "check": check_id,
        "corner": cond.corner,
        "mc": cond.mc,
        "axes": {key: _jsonable(val) for key, val in cond.axes.items()},
    }


def _sim_hashes(ctx: Context) -> list[str]:
    """Successful run hashes plus any sim that failed before returning a Run."""
    hashes = [run.sim_hash for run in ctx.runs]
    for sim_hash in ctx.failed_sims:
        if sim_hash not in hashes:
            hashes.append(sim_hash)
    return hashes


def _jsonable(value: Any) -> Any:
    if isinstance(value, float):
        return float(value)
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    return value


__all__ = [
    "Engine",
    "design_hash",
    "find_project",
    "git_provenance",
    "measure_hash",
    "new_invocation",
    "resolve_invocation",
]
