"""In-process DAG scheduler with adaptive bisection nodes."""

from __future__ import annotations

import concurrent.futures
import os
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from averif.checks import aggregate_checks, exit_code, format_check_line, verdict_of
from averif.executor.timing import round_s
from averif.planner import Condition

if TYPE_CHECKING:
    from averif.runner import Engine


@dataclass(frozen=True)
class EvalNode:
    """One planned (measure, condition) evaluation unit."""

    check_id: str
    measure: Callable
    condition: Condition
    static: dict[str, Any]
    priority: int = 0


def sequential_requested() -> bool:
    """`AVERIF_SEQUENTIAL=1` keeps the single-threaded fallback path."""
    return os.environ.get("AVERIF_SEQUENTIAL", "").strip().lower() in {"1", "true", "yes"}


def build_eval_nodes(engine: Engine) -> list[EvalNode]:
    """Expand checks × conditions; prioritize SearchNode (bisection) work."""
    nodes: list[EvalNode] = []
    for check in engine.plan.checks:
        is_search = any(
            sim.search for _cond, record in engine.plan.traces.get(check.id, []) for sim in record.sims
        )
        priority = 10 if is_search else 0
        for cond in engine.plan.conditions[check.id]:
            nodes.append(
                EvalNode(
                    check_id=check.id,
                    measure=check.measure,
                    condition=cond,
                    static=dict(check.args),
                    priority=priority,
                )
            )
    nodes.sort(key=lambda node: (-node.priority, node.check_id, _cond_sort_key(node.condition)))
    return nodes


def run_scheduler(engine: Engine, *, finalize: bool = True) -> int:
    """Run independent condition nodes in parallel; sims take license slots."""
    engine.begin_invocation()
    if engine.progress is not None:
        engine.progress.set_phase("running")
    nodes = build_eval_nodes(engine)
    for node in nodes:
        engine.events.emit(
            "queued",
            check=node.check_id,
            corner=node.condition.corner,
            mc=node.condition.mc,
            priority=node.priority,
        )

    if sequential_requested() or len(nodes) <= 1:
        for node in nodes:
            _evaluate_timed(engine, node)
        engine.record_missing_conditions()
        return _finalize(engine) if finalize else 0

    # More worker threads than slots so waiting_slot threads can park while others run.
    slot_cap = engine.slots.max_jobs if engine.slots is not None else 1
    workers = min(len(nodes), max(slot_cap * 2, 4))
    interrupt = False

    def _run_node(node: EvalNode) -> Any:
        return _evaluate_timed(engine, node)

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_run_node, node) for node in nodes]
        try:
            for future in concurrent.futures.as_completed(futures):
                future.result()
        except KeyboardInterrupt:
            interrupt = True
            for future in futures:
                future.cancel()
            # Wait for in-flight sims to finish so slots/store stay consistent.
            pool.shutdown(wait=True, cancel_futures=True)
            engine.events.emit("interrupted", reason="KeyboardInterrupt")

    engine.record_missing_conditions()
    if not finalize:
        return 130 if interrupt else 0
    code = _finalize(engine)
    return 130 if interrupt else code


def print_verdict_summary(
    summarized: list[dict[str, Any]],
    verdict: str,
    directory: Any,
    engine_name: str,
) -> None:
    """Print per-check status lines and the overall verdict banner."""
    for item in summarized:
        print(format_check_line(item))
    shown = verdict
    if engine_name == "fake":
        shown = f"{verdict} (fake engine, synthetic data)"
    print(f"verdict {shown}  ({directory})")


def _evaluate_timed(engine: Engine, node: EvalNode) -> Any:
    t0 = time.perf_counter()
    engine.events.emit(
        "node_started",
        check=node.check_id,
        corner=node.condition.corner,
        mc=node.condition.mc,
    )
    try:
        return engine.evaluate(node.measure, node.condition, node.static, node.check_id)
    finally:
        engine.events.emit(
            "node_finished",
            check=node.check_id,
            corner=node.condition.corner,
            mc=node.condition.mc,
            duration_s=round_s(time.perf_counter() - t0),
        )
        if engine.progress is not None:
            engine.progress.node_done()


def _finalize(engine: Engine) -> int:
    if engine.progress is not None and engine.progress.phase != "interrupted":
        engine.progress.set_phase("done")
    summarized = aggregate_checks(engine.plan.checks, engine.rows)
    verdict = verdict_of(engine.plan.checks, summarized)
    if getattr(engine, "write_outputs_enabled", True):
        engine.write_outputs(summarized, verdict)
    print_verdict_summary(summarized, verdict, engine.directory, engine.engine_name)
    return exit_code(verdict)


def _cond_sort_key(cond: Condition) -> tuple:
    # Run chunk leaders (offset 0 within each chunk) first so parallel worker
    # slots each launch a distinct Spectre MC chunk instead of parking on one.
    if cond.mc is not None and cond.mc_chunk_start is not None and cond.mc_chunk_count > 1:
        chunk_offset = int(cond.mc) - int(cond.mc_chunk_start)
    else:
        chunk_offset = 0
    return (
        cond.corner,
        chunk_offset,
        -1 if cond.mc is None else int(cond.mc),
        tuple(sorted((key, repr(val)) for key, val in cond.axes.items())),
    )
