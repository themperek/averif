"""ngspice adapter (.cir rendering, binary .raw reader, OSDI / Verilog-A models)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from averif.config import DEFAULT_TIMEOUT_S
from averif.measure import Wave
from averif.oppoint import DeviceOp, OpPoint, normalize_mos_op
from averif.render import substitute
from averif.sim.base import Rendered, SimRequest, require_save_list, wants_save_all
from averif.sim.common import (
    broadcast_wave,
    find_binary,
    load_setup_env,
    lookup_signal,
    prepare_work_dir,
    run_sim_process,
    substitution_values,
)
from averif.sim.raw import read_raw
from averif.units import format_compact

# Bump when deck rendering or failure classification changes: the tag is part
# of the sim hash, so a bump invalidates cached sims judged by the old rules
# (e.g. ngspice runs that aborted mid-analysis but exited 0 with a raw file).
VERSION_TAG = "ngspice-osdi-mc-5"

_NOISE_LINE = re.compile(r"(?im)^\s*\.noise\b")
_OP_LINE = re.compile(r"(?im)^\s*\.op\b")
_LIB_OR_INCLUDE = re.compile(
    r"""(?ix)^\s*(?P<cmd>\.lib|\.include)\s+(?P<q>["']?)(?P<path>[^\s"']+)(?P=q)(?P<rest>.*)$"""
)
# ngspice exits 0 even when an analysis aborts partway (e.g. timestep too
# small during a transient), leaving a truncated .raw that looks like a
# completed run. Any of these in the log means the waveform is incomplete
# and the sim must count as failed, not as a clean "no event" result.
_FATAL_LOG_MARKERS = (
    "fatal error in ngspice",
    "error: could not find library",
    "simulation(s) aborted",
    "timestep too small",
)
def resolve_ngspice_binary(binary: str = "ngspice") -> str:
    """Resolve ngspice from PATH, then the active interpreter prefix."""
    if Path(binary).is_file():
        return str(Path(binary).resolve())
    found = shutil.which(binary)
    if found:
        return found
    candidate = Path(sys.prefix) / "bin" / "ngspice"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate.resolve())
    return binary


class NgspiceSimulator:
    """Portable SPICE `.cir` adapter. Spectre-only analyses (``.scs``) are rejected."""

    name = "ngspice"
    version_tag = VERSION_TAG

    def __init__(
        self,
        binary: str = "ngspice",
        *,
        options: dict[str, Any] | None = None,
        num_threads: int | None = None,
        setup: str | Path | None = None,
        setup_dir: Path | None = None,
        timeout_s: int = DEFAULT_TIMEOUT_S,
    ):
        self.binary = resolve_ngspice_binary(binary)
        self.timeout_s = timeout_s
        self.options: dict[str, str] = {
            str(key): str(val) for key, val in (options or {}).items()
        }
        # None = ngspice's own default; only a user-configured value is applied.
        self.num_threads = None if num_threads is None else max(1, int(num_threads))
        self.setup = str(setup or "").strip()
        self.setup_dir = Path(setup_dir).resolve() if setup_dir is not None else None
        self._cached_env: dict[str, str] | None = None

    def _sim_env(self) -> dict[str, str]:
        if not self.setup:
            return os.environ.copy()
        if self._cached_env is None:
            self._cached_env = load_setup_env(self.setup, base_dir=self.setup_dir)
        return dict(self._cached_env)

    def version(self) -> str:
        try:
            env = self._sim_env()
        except RuntimeError:
            return "ngspice-unknown"
        resolved = find_binary(self.binary, env)
        if not resolved:
            return "ngspice-missing"
        try:
            proc = subprocess.run(
                [resolved, "-v"],
                capture_output=True,
                text=True,
                timeout=30,
                env=env,
            )
        except (OSError, subprocess.TimeoutExpired):
            return "ngspice-unknown"
        for line in (proc.stdout or proc.stderr or "").splitlines():
            if "ngspice" in line.lower():
                return line.strip()
        return "ngspice"

    def check_supported(self, request: SimRequest) -> None:
        if request.testbench.suffix.lower() == ".scs":
            raise RuntimeError(
                f"ngspice cannot render Spectre-native testbench {request.testbench.name} "
                "(Spectre deck .scs); use --sim spectre or expect not_evaluated"
            )
        if request.analysis_template is not None and request.analysis_template.suffix.lower() == ".scs":
            raise RuntimeError(
                f"ngspice cannot render Spectre-native analysis {request.analysis_template.name} "
                "(Spectre deck .scs); use --sim spectre or expect not_evaluated"
            )
        if request.mc is not None:
            variations = request.mc_variations or "mismatch"
            if variations != "mismatch":
                raise RuntimeError(
                    f"ngspice: MonteCarlo.variations={variations!r} is not implemented "
                    "(only 'mismatch' via the mc corner); use --sim spectre for "
                    "'process' or 'all'"
                )

    def render(self, request: SimRequest) -> Rendered:
        self.check_supported(request)

        params = dict(request.params)
        # None when the user supplied no temperature: no TEMP line is emitted
        # and ngspice's own default applies.
        temperature = request.temperature if request.temperature is not None else params.get("temperature")
        values = substitution_values(request, temperature)

        tb_text = substitute(
            request.testbench.read_text(encoding="utf-8"),
            values,
            source=str(request.testbench),
        )
        analysis_text = _analysis_block(request, values)

        dut = Path(request.netlist).resolve()
        corner = Path(request.corner_file).resolve() if request.corner_file else None
        corner_lines = _absolutize_corner(corner) if corner is not None else []
        param_lines = " ".join(f"{name}={format_compact(float(val))}" for name, val in sorted(params.items()))
        # Selective by default: never fall back to `.save all` unless asked.
        if wants_save_all(request.save):
            save_line = "all"
        else:
            require_save_list(request.save, simulator="ngspice")
            save_exprs = [_save_expr(request.resolved.get(token, token)) for token in request.save]
            seen: set[str] = set()
            save_unique: list[str] = []
            for expr in save_exprs:
                key = expr.lower()
                if key not in seen:
                    seen.add(key)
                    save_unique.append(expr)
            save_line = " ".join(save_unique)

        osdi_files = _discover_osdi(corner) if corner is not None else []
        raw_name = _raw_filename(request.analysis)
        # .noise leaves the integrated totals (noise2) as the current plot; the
        # spectra (onoise_spectrum, inoise_spectrum vs frequency) live in noise1.
        is_noise = _NOISE_LINE.search(analysis_text) is not None
        is_op = _OP_LINE.search(analysis_text) is not None
        control: list[str] = [".control"]
        # ngspice's own default is num_threads=8 and it calls omp_set_num_threads,
        # which overrides OMP_NUM_THREADS. Parallelism across sims is max_jobs.
        # Emit only when the user configured num_threads; otherwise ngspice's
        # default applies.
        if self.num_threads is not None:
            control.append(f"set num_threads={self.num_threads}")
        for osdi in osdi_files:
            # ngspice treats quotes as part of the path; keep pre_osdi unquoted.
            control.append(f"pre_osdi {osdi}")
        control.append("run")
        if is_noise:
            control.append("setplot noise1")
        if is_op:
            control.append("show > raw/oppoint.txt")
        control.extend([f"write raw/{raw_name}", "quit", ".endc"])

        option_lines: list[str] = []
        if temperature is not None:
            option_lines.append(f".option TEMP={float(temperature):.6g}")
        if self.options:
            extra = " ".join(f"{key}={val}" for key, val in sorted(self.options.items()))
            option_lines.append(f".option {extra}")
        # Seed agauss()/gauss() only when the user set MonteCarlo.seed, so
        # sample i is stable across bisect trials; otherwise ngspice's RNG
        # default applies.
        if request.mc is not None and request.mc_seed is not None:
            option_lines.append(f".option seed={request.mc_seed + max(int(request.mc), 1)}")

        lines = [
            "* Generated by averif sim/ngspice.py — do not edit",
            *option_lines,
            f".param {param_lines}" if param_lines else "* no params",
            *corner_lines,
            f'.include "{dut}"',
            "",
            tb_text.rstrip(),
            "",
            "* noise vectors are not node saves" if is_noise else f".save {save_line}",
            analysis_text.rstrip(),
            *control,
            ".end",
        ]
        text = "\n".join(lines) + "\n"
        seed = [dut, request.testbench]
        if corner is not None:
            seed.insert(0, corner)
        if request.analysis_template is not None:
            seed.append(request.analysis_template)
        seed.extend(osdi_files)
        search_paths = [dut.parent, request.testbench.parent]
        if corner is not None:
            search_paths = [corner.parent, corner.parent / "models", *search_paths]
        return Rendered(
            text=text,
            filename="top.cir",
            seed_files=seed,
            search_paths=search_paths,
        )

    def run(self, rendered: Rendered, work_dir: Path) -> dict[str, Any]:
        deck_path, raw_dir = prepare_work_dir(rendered, work_dir)
        try:
            env = self._sim_env()
        except RuntimeError as exc:
            return {
                "ok": False,
                "returncode": 127,
                "log": str(exc),
                "raw_dir": raw_dir,
            }
        resolved = find_binary(self.binary, env)
        if not resolved:
            return {
                "ok": False,
                "returncode": 127,
                "log": f"{self.binary} not found (install ngspice on PATH, e.g. container /usr/local/bin)",
                "raw_dir": raw_dir,
            }

        # Match [simulator.ngspice].num_threads when the user configured it.
        # ngspice is linked with OpenMP and otherwise starts several threads;
        # max_jobs is the other axis. When unset, leave ngspice's own default
        # alone (including not inheriting a thread pin from this process).
        if self.num_threads is not None:
            threads = str(self.num_threads)
            env["OMP_NUM_THREADS"] = threads
            env["OMP_THREAD_LIMIT"] = threads
        else:
            env.pop("OMP_NUM_THREADS", None)
            env.pop("OMP_THREAD_LIMIT", None)
        cmd = [resolved, "-b", "-o", str(Path(work_dir) / "sim.log"), str(deck_path)]

        # Single attempt, deck exactly as rendered. averif never rewrites
        # simulation parameters (integration method, gmin, tolerances, ...):
        # those belong to the user's deck or [simulator.ngspice].options.
        # ngspice can abort a transient mid-analysis (timestep too small) yet
        # exit 0 with a truncated .raw; the fatal-marker check below counts
        # such a run as failed rather than a clean-looking waveform.
        returncode, log = run_sim_process(
            cmd, work_dir=Path(work_dir), env=env, timeout=self.timeout_s or None
        )
        if returncode == 124 and "timed out" in log.lower():
            return {
                "ok": False,
                "returncode": 124,
                "log": f"ngspice {log}",
                "raw_dir": raw_dir,
            }
        raw_files = list(raw_dir.glob("*.raw"))
        log_l = log.lower()
        fatal = any(marker in log_l for marker in _FATAL_LOG_MARKERS)
        ok = returncode == 0 and bool(raw_files) and not fatal
        return {
            "ok": ok,
            "returncode": returncode,
            "log": log,
            "raw_dir": raw_dir,
            "analyses": {path.stem: str(path) for path in raw_files},
        }

    def list_signals(self, raw_dir: Path) -> list[str]:
        parsed = read_raw(_select_raw_path(Path(raw_dir)))
        return sorted(parsed["signals"], key=str.lower)

    def dataset(self, raw_dir: Path, save: tuple[str, ...], resolved: dict[str, str]) -> dict[str, Wave]:
        path = _select_raw_path(Path(raw_dir))
        parsed = read_raw(path)
        x = parsed["x"]
        signals = parsed["signals"]
        phases = parsed["phase_deg"]

        if wants_save_all(save):
            tokens = tuple(sorted(signals, key=str.lower))
            mapping = {name: name for name in tokens}
        else:
            tokens = save
            mapping = resolved

        waves: dict[str, Wave] = {}
        for token in tokens:
            net = mapping.get(token, token)
            series = lookup_signal(signals, _aliases(net))
            if series is None:
                raise KeyError(f"signal {net!r} (from {token!r}) missing in {path}")
            phase = lookup_signal(phases, _aliases(net))
            waves[token] = broadcast_wave(x, series, phase, source=str(path), signal=net)
        return waves

    def oppoint(self, raw_dir: Path) -> OpPoint | None:
        path = Path(raw_dir) / "oppoint.txt"
        if not path.is_file():
            return None
        return parse_ngspice_show(path.read_text(encoding="utf-8", errors="replace"))


def parse_ngspice_show(text: str) -> OpPoint:
    """Parse ``ngspice`` ``show`` tabular output into an ``OpPoint``."""
    devices: dict[str, DeviceOp] = {}
    hint = ""
    current_names: list[str] = []
    current_models: list[str] = []
    current_params: list[dict[str, float]] = []

    def _flush() -> None:
        if not current_names:
            return
        for idx, raw_name in enumerate(current_names):
            model = current_models[idx] if idx < len(current_models) else ""
            params = current_params[idx] if idx < len(current_params) else {}
            dev = normalize_mos_op(raw_name, model, params, hint=hint)
            if dev is None:
                continue
            key = dev.name if dev.name not in devices else dev.raw_name
            devices[key] = dev

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            _flush()
            current_names = []
            current_models = []
            current_params = []
            continue
        if ":" in line and not line.lower().startswith(("device ", "model ")):
            # Section banner such as "Mos1: Level 1 MOSfet..." or "PSP103VA: ..."
            tokens = line.split()
            if tokens and tokens[0].endswith(":"):
                _flush()
                hint = line
                current_names = []
                current_models = []
                current_params = []
                continue
        parts = line.split()
        if len(parts) < 2:
            continue
        head = parts[0].lower()
        if head == "device":
            _flush()
            current_names = parts[1:]
            current_models = [""] * len(current_names)
            current_params = [{} for _ in current_names]
            continue
        if not current_names:
            continue
        if head == "model":
            current_models = parts[1 : 1 + len(current_names)]
            continue
        values = parts[1 : 1 + len(current_names)]
        for idx, raw_val in enumerate(values):
            try:
                current_params[idx][head] = float(raw_val)
            except ValueError:
                continue

    _flush()
    return OpPoint(devices)


def _select_raw_path(raw_dir: Path) -> Path:
    raw_files = sorted(raw_dir.glob("*.raw"))
    if not raw_files:
        raise FileNotFoundError(f"no .raw files under {raw_dir}")
    for name in ("ac.raw", "dcop.raw", "tran.raw", "dc.raw"):
        candidate = raw_dir / name
        if candidate.is_file():
            return candidate
    return raw_files[0]


def _analysis_block(request: SimRequest, values: dict[str, str]) -> str:
    template = request.analysis_template
    if template is not None and template.is_file() and template.suffix.lower() == ".cir":
        return substitute(template.read_text(encoding="utf-8"), values, source=str(template))
    # Parameter-free name mapping only; averif does not invent sweep ranges.
    if request.analysis in ("dcop", "dc", "op"):
        return ".op"
    raise RuntimeError(
        f"ngspice adapter: no analysis template for {request.analysis!r}; "
        f"provide analyses/{request.analysis}.cir in the project"
    )


def _raw_filename(analysis: str) -> str:
    if analysis in ("dcop", "dc", "op"):
        return "dcop.raw"
    if analysis == "ac":
        return "ac.raw"
    if analysis == "tran":
        return "tran.raw"
    return f"{analysis}.raw"


def _absolutize_corner(corner: Path) -> list[str]:
    """Emit corner lines with absolute `.lib` / `.include` paths for store cwd."""
    text = corner.read_text(encoding="utf-8")
    base = corner.parent
    models = base / "models"
    out: list[str] = [f"* corner {corner}"]
    for line in text.splitlines():
        stripped = line.split("*", 1)[0].strip()
        if not stripped:
            out.append(line)
            continue
        match = _LIB_OR_INCLUDE.match(stripped)
        if not match:
            out.append(line)
            continue
        ref = match.group("path")
        resolved = _resolve_corner_path(ref, base, models)
        if resolved is None:
            out.append(line)
            continue
        cmd = match.group("cmd").lower()
        rest = match.group("rest") or ""
        out.append(f'{cmd} "{resolved}"{rest}')
    return out


def _resolve_corner_path(ref: str, base: Path, models: Path) -> Path | None:
    candidate = Path(ref)
    if candidate.is_absolute() and candidate.is_file():
        return candidate.resolve()
    for root in (base, models):
        path = (root / ref).resolve()
        if path.is_file():
            return path
        # bare `cornerMOSlv.lib` under models/
        path = (root / Path(ref).name).resolve()
        if path.is_file():
            return path
    return None


def _discover_osdi(corner: Path) -> list[Path]:
    """Locate compiled `*.osdi` files next to the PDK corner, or via AVERIF_OSDI_DIR."""
    candidates: list[Path] = [corner.parent / "osdi"]
    env = os.environ.get("AVERIF_OSDI_DIR")
    if env:
        candidates.append(Path(env).expanduser())

    found: list[Path] = []
    seen: set[Path] = set()
    for directory in candidates:
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.osdi")):
            resolved = path.resolve()
            if resolved.is_file() and resolved not in seen:
                seen.add(resolved)
                found.append(resolved)
        if found:
            break
    return found


def _save_expr(net: str) -> str:
    """Map design roles (including Spectre `Vdd:p`) to ngspice `.save` expressions."""
    if ":" in net:
        name, port = net.split(":", 1)
        if port.lower() in {"p", "i", "plus", "branch"}:
            return f"i({name})"
        return f"v({name})"
    lower = net.lower()
    if lower.endswith("#branch") or lower.startswith("i("):
        return net if net.startswith("i(") else f"i({net.split('#', 1)[0]})"
    if lower.startswith("v("):
        return net
    return f"v({net})"


def _aliases(net: str) -> list[str]:
    names = [net]
    lower = net.lower()
    if ":" in net:
        name, port = net.split(":", 1)
        names.extend(
            [
                f"i({name})",
                f"i({name.lower()})",
                f"i({name.upper()})",
                f"{name}#branch",
                f"{name.lower()}#branch",
            ]
        )
        if port.lower() in {"p", "i", "plus", "branch"}:
            names.extend([f"i({name})", f"{name}#branch"])
    if lower.startswith("v(") and lower.endswith(")"):
        inner = net[2:-1]
        names.extend([inner, f"v({inner})", f"v({inner.lower()})"])
    elif not lower.startswith("i("):
        names.extend([f"v({net})", f"v({net.lower()})", f"V({net})"])
    if lower in {"vdd:p", "vdd.p"}:
        names.extend(["i(vdd)", "i(Vdd)", "vdd#branch", "Vdd#branch"])
    return names


def get_simulator(
    binary: str = "ngspice",
    *,
    options: dict[str, Any] | None = None,
    num_threads: int | None = None,
) -> NgspiceSimulator:
    return NgspiceSimulator(binary=binary, options=options, num_threads=num_threads)
