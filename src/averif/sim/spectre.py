"""Spectre adapter (mixed .scs/.cir rendering, psfbin via psf-parser, ahdl PSP, stb)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from averif.config import DEFAULT_TIMEOUT_S
from averif.errors import PlanError
from averif.measure import Wave
from averif.oppoint import DeviceOp, OpPoint, normalize_mos_op
from averif.render import substitute
from averif.sim.base import (
    SAVE_ALL_TOKENS,
    Rendered,
    SimRequest,
    require_save_list,
    spectre_save_mode,
    wants_save_all,
)
from averif.sim.common import (
    broadcast_wave,
    find_binary,
    load_setup_env,
    lookup_signal,
    prepare_work_dir,
    run_sim_process,
    substitution_values,
)
from averif.sim.psf import find_analysis_files, read_psf, read_psf_oppoint
from averif.store.runs import harvest_ahdl_to_cache, seed_ahdl_from_cache
from averif.units import format_compact

VERSION_TAG = "spectre-psfbin-mc-5"
_SPECTRE_AXIS = {
    "stb": "freq",
    "ac": "freq",
    "noise": "freq",
    "tran": "time",
    "dc": "dc",
}


class SpectreSimulator:
    """Cadence Spectre adapter. The binary must be on PATH, with a license configured."""

    name = "spectre"
    version_tag = VERSION_TAG

    def __init__(
        self,
        binary: str = "spectre",
        *,
        ahdl_cache_dir: Path | str | None = None,
        options: dict[str, Any] | None = None,
        rawfmt: str = "psfbin",
        verilog_a: Iterable[Path | str] | None = None,
        setup: str | Path | None = None,
        setup_dir: Path | None = None,
        timeout_s: int = DEFAULT_TIMEOUT_S,
    ):
        self.binary = binary
        self.timeout_s = timeout_s
        # Shared ``<deck>.ahdlSimDB`` across content-addressed sim dirs (PSP103VA).
        self.ahdl_cache_dir = Path(ahdl_cache_dir) if ahdl_cache_dir is not None else None
        # Only user-configured [simulator.spectre].options; Spectre's own
        # defaults apply for everything else.
        self.options: dict[str, str] = {
            str(key): str(val) for key, val in (options or {}).items()
        }
        self.rawfmt = str(rawfmt or "psfbin")
        self.verilog_a: list[Path] = [Path(path).resolve() for path in (verilog_a or ())]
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
            return "spectre-unknown"
        resolved = find_binary(self.binary, env)
        if not resolved:
            return "spectre-missing"
        try:
            proc = subprocess.run(
                [resolved, "-W"],
                capture_output=True,
                text=True,
                timeout=30,
                env=env,
            )
        except (OSError, subprocess.TimeoutExpired):
            return "spectre-unknown"
        for line in (proc.stdout or proc.stderr or "").splitlines():
            if "sub-version" in line.lower() or line.strip().startswith("23.") or "version" in line.lower():
                return line.strip()
        return "spectre"

    def check_supported(self, request: SimRequest) -> None:
        return None

    def render(self, request: SimRequest) -> Rendered:
        self.check_supported(request)
        params = dict(request.params)
        # None when the user supplied no temperature: no temp= is emitted
        # and Spectre's own default applies.
        temperature = request.temperature if request.temperature is not None else params.get("temperature")
        values = _substitution_values(request, temperature)

        tb_text = substitute(
            request.testbench.read_text(encoding="utf-8"),
            values,
            source=str(request.testbench),
        )
        analysis_lines = _analysis_lines(request, values)

        save_mode = spectre_save_mode(request.save)
        save_all = save_mode != "selected"
        if not save_all:
            require_save_list(request.save, simulator="spectre")
        save_nets = [
            request.resolved.get(token, token)
            for token in request.save
            if str(token).lower() not in SAVE_ALL_TOKENS
        ]
        # stb writes loopGain itself; avoid insisting on probe current saves.
        if request.analysis == "stb":
            save_nets = [net for net in save_nets if net.lower() not in {"loopgain"}]

        corner = Path(request.corner_file).resolve() if request.corner_file else None
        dut = Path(request.netlist).resolve()
        param_lines = " ".join(f"{name}={format_compact(float(val))}" for name, val in sorted(params.items()))
        save_line = " ".join(_escape_spectre_net(net) for net in save_nets) if save_nets else ""
        opt_parts: list[str] = []
        if temperature is not None:
            opt_parts.append(f"temp={float(temperature):.6g}")
        for key, val in self.options.items():
            if key == "temp":
                # An explicit temperature axis/param wins over config; a
                # config temp is emitted only when no explicit one exists.
                if temperature is None:
                    opt_parts.append(f"temp={val}")
                continue
            opt_parts.append(f"{key}={val}")
        # rawfmt is output plumbing, not a simulation parameter: Spectre only
        # honors binary PSF when rawfmt=psfbin is on simulatorOptions (the
        # -format CLI flag alone is not sufficient), so it is always stated
        # from config (default psfbin = Spectre's own default format).
        if "rawfmt" not in self.options:
            opt_parts.append(f"rawfmt={self.rawfmt}")
        options_stmt = (
            "simulatorOptions options " + " ".join(opt_parts) if opt_parts else None
        )

        lines = [
            "// Generated by averif sim/spectre.py — do not edit",
            "simulator lang=spectre",
            "global 0",
        ]
        if corner is not None:
            lines.append(f'include "{corner}"')
        for va_file in self.verilog_a:
            if not va_file.is_file():
                raise PlanError(f"Spectre Verilog-A file not found: {va_file}")
            lines.append(f'ahdl_include "{va_file}"')
        lines.extend(
            [
                "",
                "simulator lang=spice",
                f".param {param_lines}" if param_lines else "* no params",
                f'.include "{dut}"',
                "",
                tb_text.rstrip(),
                "",
                "simulator lang=spectre",
                *([options_stmt] if options_stmt else []),
                f"saveOptions options save={save_mode}",
            ]
        )
        if save_line and not save_all:
            lines.append(f"save {save_line}")
        mc_firstrun = (
            request.mc_chunk_start
            if (request.mc is not None and request.mc_chunk_start is not None and request.mc_chunk_count > 1)
            else request.mc
        )
        mc_numruns = (
            max(int(request.mc_chunk_count), 1)
            if (request.mc is not None and request.mc_chunk_start is not None and request.mc_chunk_count > 1)
            else 1
        )
        lines.extend(
            _maybe_wrap_montecarlo(
                analysis_lines,
                mc_firstrun,
                numruns=mc_numruns,
                variations=request.mc_variations or "mismatch",
                seed=request.mc_seed,
            )
        )
        text = "\n".join(lines) + "\n"
        seed = [dut, request.testbench, *self.verilog_a]
        if corner is not None:
            seed.insert(0, corner)
        if request.analysis_template is not None:
            seed.append(request.analysis_template)
        search_paths = [dut.parent, request.testbench.parent, *(va.parent for va in self.verilog_a)]
        if corner is not None:
            search_paths = [corner.parent, *search_paths]
        return Rendered(
            text=text,
            filename="top.scs",
            seed_files=seed,
            search_paths=search_paths,
        )

    def run(self, rendered: Rendered, work_dir: Path) -> dict[str, Any]:
        work_dir = Path(work_dir)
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
                "log": f"{self.binary} not found on PATH",
                "raw_dir": raw_dir,
            }

        # max_jobs can exceed the free licenses; queue for one instead of failing.
        license_wait_s = _license_wait_s()
        cmd = [
            resolved,
            "+l",
            str(work_dir / "sim.log"),
            "+lqtimeout",
            str(license_wait_s),
            "-format",
            self.rawfmt,
            "-raw",
            str(raw_dir),
            str(deck_path),
        ]
        # Reuse shared PSP103VA compile (~13 s) across vos/corner hashes.
        seed_ahdl_from_cache(work_dir, self.ahdl_cache_dir, rendered.filename)
        returncode, log = run_sim_process(
            cmd,
            work_dir=work_dir,
            env=env,
            timeout=self.timeout_s + license_wait_s if self.timeout_s else None,
        )
        ok = returncode == 0 and "fatal" not in log.lower()
        analyses = find_analysis_files(raw_dir)
        if not analyses:
            ok = False
        # Promote a fresh compile into the store-wide cache; keep a symlink locally.
        harvest_ahdl_to_cache(work_dir, self.ahdl_cache_dir, rendered.filename)
        return {
            "ok": ok,
            "returncode": returncode,
            "log": log,
            "raw_dir": raw_dir,
            "analyses": {key: str(path) for key, path in analyses.items()},
        }

    def list_signals(self, raw_dir: Path) -> list[str]:
        chosen, arrays = _read_primary_psf(Path(raw_dir))
        skip = {_SPECTRE_AXIS.get(chosen, "")}
        names = [
            name
            for name in arrays
            if name not in skip and not str(name).endswith("__phase_deg")
        ]
        return sorted(names, key=str.lower)

    def dataset(
        self,
        raw_dir: Path,
        save: tuple[str, ...],
        resolved: dict[str, str],
        *,
        mc: int | None = None,
    ) -> dict[str, Wave]:
        raw_dir = Path(raw_dir)
        chosen, arrays = _read_primary_psf(raw_dir, mc_index=mc)
        if chosen == "dc":
            x_name = "dc" if "dc" in arrays else "time"
        else:
            x_name = _SPECTRE_AXIS.get(chosen, "time")
        x = np.asarray(arrays[x_name], dtype=float) if x_name in arrays else np.asarray([0.0], dtype=float)

        if wants_save_all(save):
            skip = {_SPECTRE_AXIS.get(chosen, "")}
            tokens = tuple(
                sorted(
                    (name for name in arrays if name not in skip and not str(name).endswith("__phase_deg")),
                    key=str.lower,
                )
            )
            mapping = {name: name for name in tokens}
        else:
            tokens = save
            mapping = resolved

        waves: dict[str, Wave] = {}
        for token in tokens:
            net = mapping.get(token, token)
            series = lookup_signal(arrays, _aliases(net))
            if series is None and chosen == "stb":
                # Probe role maps to Spectre loopGain, not the iprobe current.
                series = lookup_signal(arrays, _aliases("loopGain"))
            if series is None:
                raise KeyError(_missing_signal_message(net, token, raw_dir, chosen))
            phase = lookup_signal(arrays, [f"{alias}__phase_deg" for alias in _aliases(net)])
            if phase is None and chosen == "stb":
                phase = lookup_signal(arrays, [f"{alias}__phase_deg" for alias in _aliases("loopGain")])
            waves[token] = broadcast_wave(
                x,
                series,
                phase,
                source=str(raw_dir),
                signal=net,
                collapse_scalar_x=True,
            )
        return waves

    def oppoint(self, raw_dir: Path, *, mc: int | None = None) -> OpPoint | None:
        files = find_analysis_files(Path(raw_dir), mc_index=mc)
        info_path = files.get("oppoint")
        if info_path is None:
            return None
        records = read_psf_oppoint(info_path)
        if not records:
            return None
        devices: dict[str, DeviceOp] = {}
        for raw_name, (model, params) in records.items():
            dev = normalize_mos_op(raw_name, model, params)
            if dev is None:
                continue
            key = dev.name if dev.name not in devices else dev.raw_name
            devices[key] = dev
        return OpPoint(devices)


def _read_primary_psf(raw_dir: Path, *, mc_index: int | None = None) -> tuple[str, dict[str, Any]]:
    files = find_analysis_files(raw_dir, mc_index=mc_index)
    for kind in ("stb", "ac", "noise", "dc", "tran"):
        if kind not in files:
            continue
        arrays = read_psf(files[kind])
        if kind == "stb":
            arrays = _normalize_stb_loop_gain(arrays)
        elif kind == "noise" and "out" in arrays:
            # ngspice-compatible name for the output noise density (V/sqrt(Hz)).
            arrays.setdefault("onoise_spectrum", arrays["out"])
        return kind, arrays
    suffix = f" (mc={mc_index})" if mc_index is not None else ""
    raise FileNotFoundError(f"no PSF analysis files under {raw_dir}{suffix}")


def _substitution_values(request: SimRequest, temperature: float | None) -> dict[str, str]:
    values = substitution_values(request, temperature)
    # Prefer concrete probe instance for stb templates.
    probe = _stb_probe_name(request)
    if probe:
        values.setdefault("feedback_probe", probe)
    return values


def _stb_probe_name(request: SimRequest) -> str | None:
    for token, net in request.resolved.items():
        if token.endswith("feedback_probe") or net.lower().startswith("iprobe"):
            return net
    for token, net in request.resolved.items():
        if request.analysis == "stb":
            return net
    return None


def _analysis_lines(request: SimRequest, values: dict[str, str]) -> list[str]:
    template = request.analysis_template
    if template is not None and template.is_file() and template.suffix.lower() == ".scs":
        text = substitute(template.read_text(encoding="utf-8"), values, source=str(template))
        lines = [line.rstrip() for line in text.splitlines() if line.strip() and not line.strip().startswith("//")]
        if lines:
            return lines
    # Portable .cir analysis templates (e.g. `.tran 1p {tstop}`) → Spectre statements.
    if template is not None and template.is_file() and template.suffix.lower() == ".cir":
        translated = _cir_analysis_to_spectre(template, values, request.analysis)
        if translated:
            return translated
    return _spectre_analyses(request)


def _maybe_wrap_montecarlo(
    analysis_lines: list[str],
    mc: int | None,
    *,
    numruns: int = 1,
    variations: str = "mismatch",
    seed: int | None = None,
) -> list[str]:
    """Wrap analyses in a Spectre ``montecarlo`` block (single draw or chunk).

    ``firstrun=<mc>`` with ``numruns=<numruns>`` generates the exact same
    realizations for sample indices ``firstrun .. firstrun + numruns - 1`` as
    individual ``numruns=1`` runs with the same ``seed``.
    The ``seed=`` token is emitted only when the user set ``MonteCarlo.seed``.
    ``variations`` is Spectre's mismatch|process|all (from MonteCarlo.variations).
    Requires a ``statistics`` block in the corner (see generated ``mc.scs``).
    ``donominal=no`` excludes the nominal run from the draw(s).
    """
    if mc is None:
        return analysis_lines
    firstrun = max(int(mc), 1)
    runs = max(int(numruns), 1)
    # Options statements are global; only analyses go inside the montecarlo block.
    options = [line for line in analysis_lines if " options " in f" {line} "]
    seed_token = f"seed={seed} " if seed is not None else ""
    wrapped = options + [
        (
            f"mcAverif montecarlo numruns={runs} firstrun={firstrun} {seed_token}"
            f"variations={variations} donominal=no savefamilyplots=yes {{"
        )
    ]
    for line in analysis_lines:
        if line in options:
            continue
        wrapped.append(f"    {line}" if line.strip() else line)
    wrapped.append("}")
    return wrapped


def _license_wait_s() -> int:
    """Seconds Spectre may queue for a license (``AVERIF_SPECTRE_LICENSE_WAIT``, default 1800)."""
    raw = os.environ.get("AVERIF_SPECTRE_LICENSE_WAIT", "").strip()
    return int(raw) if raw else 1800


# No homotopy/maxiters: solver aids are the user's choice in their own deck.
_DC_OP = 'dcOp dc write="spectre.dc"'
_DC_OP_INFO = "dcOpInfo info what=oppoint where=rawfile"
_NOISE_CIR = re.compile(
    r"(?i)\.noise\s+v\(\s*([^,\s)]+)\s*(?:,\s*([^\s)]+)\s*)?\)\s+(\S+)\s+dec\s+(\S+)\s+(\S+)\s+(\S+)"
)


def _cir_analysis_to_spectre(template: Path, values: dict[str, str], analysis: str) -> list[str]:
    """Translate portable SPICE analysis lines into Spectre statements.

    Supported: ``.option(s) k=v``, ``.op``, ``.tran step stop [start [maxstep]]``,
    ``.ac dec n f1 f2``, ``.dc src start stop step``, ``.noise v(p[,n]) src dec n f1 f2``.
    """
    text = substitute(template.read_text(encoding="utf-8"), values, source=str(template))
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        parts = line.split()
        kind = parts[0].lower()
        if kind in (".option", ".options"):
            settings = [item for item in parts[1:] if "=" in item]
            if settings:
                lines.append(f"{analysis}Options options " + " ".join(settings))
        elif kind == ".tran":
            stop = parts[2] if len(parts) >= 3 else values.get("tstop")
            if stop is None:
                raise RuntimeError(
                    "spectre adapter: .tran template needs a stop time "
                    f"or a tstop parameter: {raw!r}"
                )
            statement = f"{analysis} tran stop={stop}"
            if len(parts) >= 5:
                statement += f" maxstep={parts[4]}"
            lines.append(statement)
        elif kind == ".ac":
            if len(parts) >= 5 and parts[1].lower() == "dec":
                sweep = f"start={parts[3]} stop={parts[4]} dec={parts[2]}"
            else:
                raise RuntimeError(
                    "spectre adapter: unsupported .ac template "
                    f"(expected '.ac dec n f1 f2'): {raw!r}"
                )
            lines.extend([_DC_OP, f"ac ac {sweep}"])
        elif kind == ".op":
            lines.extend([_DC_OP, _DC_OP_INFO])
        elif kind == ".dc" and len(parts) >= 5:
            lines.append(
                f"{analysis} dc dev={parts[1]} param=dc start={parts[2]} stop={parts[3]} step={parts[4]}"
            )
        elif kind == ".noise" and (match := _NOISE_CIR.match(line)):
            plus, minus, source, points, start, stop = match.groups()
            lines.append(
                f"{analysis} ({plus} {minus or '0'}) noise start={start} stop={stop} "
                f"dec={points} iprobe={source}"
            )
        elif kind == ".noise":
            raise RuntimeError(
                "spectre adapter: unsupported .noise template "
                f"(expected '.noise v(p[,n]) src dec n f1 f2'): {raw!r}"
            )
    return lines


def _spectre_analyses(request: SimRequest) -> list[str]:
    analysis = request.analysis
    if analysis in ("dcop", "dc", "op"):
        return [_DC_OP, _DC_OP_INFO]
    # No invented sweep ranges: ac/stb/tran without a user template (or, for
    # tran, an explicit tstop parameter) cannot be rendered faithfully.
    if analysis == "tran" or analysis.startswith("tran_"):
        stop = request.params.get("tstop")
        if stop is not None:
            return [f"{analysis} tran stop={format_compact(float(stop))}"]
    raise RuntimeError(
        f"spectre adapter: no analysis template for {analysis!r}; provide "
        f"analyses/{analysis}.cir or analyses/{analysis}.scs in the project"
        + (" or a tstop parameter" if analysis.startswith("tran") else "")
    )
    raise RuntimeError(f"spectre adapter has no analysis mapping for {analysis!r}")


def _normalize_stb_loop_gain(arrays: dict[str, Any]) -> dict[str, Any]:
    """Shift Spectre loopGain phase so DC≈0°, matching lib.phase_margin / fake.

    Spectre Bode return-ratio loopGain is typically near ±180° at DC for
    inverting feedback; ``lib.phase_margin`` expects the fake/convention where
    PM = 180 + phase(L) at the unity-gain crossing (DC phase near 0°).
    """
    if "loopGain" not in arrays or "loopGain__phase_deg" not in arrays:
        return arrays
    out = dict(arrays)
    phase = np.asarray(out["loopGain__phase_deg"], dtype=float)
    if phase.size == 0:
        return arrays
    # Unwrap then remove DC offset so PM = 180 + phase(UGF) matches Spectre's margin.
    unwrapped = np.rad2deg(np.unwrap(np.deg2rad(phase)))
    out["loopGain__phase_deg"] = unwrapped - unwrapped[0]
    return out


def _missing_signal_message(net: str, token: str, raw_dir: Path, analysis_kind: str) -> str:
    if ":" in net:
        hint = "branch current probe is case-sensitive; check instance name in top.scs or sim.log"
    elif analysis_kind == "noise":
        hint = "noise output spectrum is saved as 'out' or 'onoise_spectrum'"
    else:
        hint = "node names are case-sensitive; check rendered deck or sim.log"
    return f"signal {net!r} (from {token!r}) missing in {raw_dir} ({hint})"


def _escape_spectre_net(net: str) -> str:
    """Escape Spectre bus delimiters ``<`` and ``>`` in ``save`` statements."""
    return re.sub(r"(?<!\\)([<>])", r"\\\1", net)


def _aliases(net: str) -> list[str]:
    names = [net]
    unescaped = net.replace(r"\<", "<").replace(r"\>", ">")
    if unescaped != net:
        names.append(unescaped)
    if ":" in unescaped:
        names.append(unescaped.replace(":", "."))
    if unescaped.lower() in ("vdd:p", "vdd.p"):
        names.extend(["Vdd:p", "VDD:p", "vdd:p"])
    if unescaped.lower() in ("loopgain", "loop_gain"):
        names.extend(["loopGain", "LOOPGAIN", "loopgain"])
    return names


def get_simulator(
    binary: str = "spectre",
    *,
    ahdl_cache_dir: Path | str | None = None,
    options: dict[str, Any] | None = None,
    rawfmt: str = "psfbin",
    verilog_a: Iterable[Path | str] | None = None,
    setup: str | Path | None = None,
    setup_dir: Path | None = None,
) -> SpectreSimulator:
    return SpectreSimulator(
        binary=binary,
        ahdl_cache_dir=ahdl_cache_dir,
        options=options,
        rawfmt=rawfmt,
        verilog_a=verilog_a,
        setup=setup,
        setup_dir=setup_dir,
    )
