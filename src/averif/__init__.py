"""averif: deterministic analog verification framework."""

import os

# Pin BLAS/OpenMP before NumPy loads. Otherwise the parent process starts one
# thread per core and, together with max_jobs ngspice processes, fills the machine.
# ngspice's own thread count is applied again in the child from project.toml.
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"
os.environ["NUMEXPR_NUM_THREADS"] = "1"
os.environ["VECLIB_MAXIMUM_THREADS"] = "1"
os.environ.setdefault("OMP_NUM_THREADS", "1")

from averif.api import RunResult, SimResult, plan, run, simulate, sweep
from averif.figures import FigureContext
from averif.measure import AnalyticDef, Context, FigureDef, Invalid, invalid, measure
from averif.oppoint import DeviceOp, OpPoint
from averif.sim import available_simulators, register_simulator
from averif.spec import MonteCarlo, Spec, ge, gt, in_range, le, lt

__version__ = "0.1.0"

__all__ = [
    "AnalyticDef",
    "Context",
    "DeviceOp",
    "FigureContext",
    "FigureDef",
    "Invalid",
    "MonteCarlo",
    "OpPoint",
    "RunResult",
    "SimResult",
    "Spec",
    "available_simulators",
    "ge",
    "gt",
    "in_range",
    "invalid",
    "le",
    "lt",
    "measure",
    "plan",
    "register_simulator",
    "run",
    "simulate",
    "sweep",
]
