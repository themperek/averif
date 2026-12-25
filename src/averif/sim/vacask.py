"""VACASK adapter (native ``.sim`` + portable SPICE ``.cir`` via CADNIP ``lang=ngspice``)."""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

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

VERSION_TAG = "vacask-1"

_CADNIP_CACHE: dict[str, bool] = {}

_LIB_OR_INCLUDE = re.compile(
    r"""(?ix)^\s*(?P<cmd>\.lib|\.include)\s+(?P<q>["']?)(?P<path>[^\s"']+)(?P=q)(?P<rest>.*)$"""
)
_SPICE_NUM_RE = re.compile(
    r"""(?ix)^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)\s*(meg|mil|[tgkmunpfa])?[a-z_]*\s*$"""
)
_SPICE_SCALES: dict[str, float] = {
    "t": 1e12,
    "g": 1e9,
    "meg": 1e6,
    "k": 1e3,
    "m": 1e-3,
    "u": 1e-6,
    "n": 1e-9,
    "p": 1e-12,
    "f": 1e-15,
    "a": 1e-18,
    "mil": 25.4e-6,
}
_SIM_ANALYSIS_RE = re.compile(
    r"""(?im)^\s*analysis\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s+(?P<kind>[A-Za-z_][A-Za-z0-9_]*)\b"""
)
_SIM_SWEEP_RE = re.compile(r"""(?im)^\s*sweep\s+[A-Za-z_][A-Za-z0-9_]*\b""")
_SWEEP_INST_RE = re.compile(r"""(?i)\binstance\s*=\s*"([^"]+)"\s+parameter\s*=\s*"dc\"""")
_SPICE_PWL_LINE_RE = re.compile(
    r"""(?ix)^\s*(?P<name>[vi][A-Za-z0-9_.$]*)\s+(?P<np>\S+)\s+(?P<nn>\S+)\s+(?P<prefix>(?:(?:dc\s+(?:'[^']*'|\{[^}]*\}|\S+)|ac\s+(?:'[^']*'|\{[^}]*\}|\S+)(?:\s+(?:'[^']*'|\{[^}]*\}|\S+))?)\s+)*)pwl\s*\((?P<pts>[^)]+)\)\s*$"""
)
_SPICE_DC_SRC_RE = re.compile(
    r"""(?ix)^(?P<indent>\s*)(?P<name>[vi][A-Za-z0-9_.$]*)\s+(?P<np>\S+)\s+(?P<nn>\S+)\s+(?:dc\s+)?(?P<val>'[^']*'|\{[^}]*\}|\S+)(?P<rest>.*)$"""
)
_LOAD_PSP103_RE = re.compile(r"""(?im)^\s*load\s+"([^"]*psp103\.osdi)\"""")


def _dc_swept_sources(analysis_lines: list[str]) -> set[str]:
    names: set[str] = set()
    for line in analysis_lines:
        for match in _SWEEP_INST_RE.finditer(line):
            names.add(match.group(1).lower())
    return names


_PWL_TOKEN_RE = re.compile(r"""'[^']*'|\{[^}]*\}|[^\s,]+""")


def _eval_pwl_token(token: str, params: dict[str, float]) -> str:
    stripped = token.strip()
    if stripped.startswith(("'", "{")) and stripped.endswith(("'", "}")):
        expr = stripped[1:-1].strip()
    else:
        expr = stripped
    if _SPICE_NUM_RE.match(expr):
        return _fmt_num(_parse_spice_number(expr))
    # Replace SPICE numeric literals inside the expression (e.g. 20n, 1.5u) with floats.
    lower_params = {k.lower(): float(v) for k, v in params.items()}

    def _replace_lit(m: re.Match[str]) -> str:
        raw = m.group(0)
        if _SPICE_NUM_RE.match(raw):
            return repr(_parse_spice_number(raw))
        return raw

    py_expr = re.sub(
        r"""\b\d+(?:\.\d*)?(?:e[+-]?\d+)?(?:meg|mil|[tgkmunpfa])?[a-z_]*\b""",
        _replace_lit,
        expr,
        flags=re.IGNORECASE,
    )
    node = ast.parse(py_expr, mode="eval")
    val = _eval_arith_ast(node.body, lower_params)
    return _fmt_num(val)


def _eval_arith_ast(node: ast.AST, env: dict[str, float]) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name):
        key = node.id.lower()
        if key in env:
            return env[key]
        raise RuntimeError(f"vacask adapter: unknown parameter {node.id!r} in PWL expression")
    if isinstance(node, ast.UnaryOp):
        operand = _eval_arith_ast(node.operand, env)
        if isinstance(node.op, ast.UAdd):
            return +operand
        if isinstance(node.op, ast.USub):
            return -operand
    if isinstance(node, ast.BinOp):
        left = _eval_arith_ast(node.left, env)
        right = _eval_arith_ast(node.right, env)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Pow):
            return left ** right
    raise RuntimeError(f"vacask adapter: unsupported expression in PWL: {ast.dump(node)}")


def _parse_pwl_prefix(prefix: str, params: dict[str, float]) -> list[str]:
    """Translate optional SPICE ``dc <val>`` and ``ac <mag> [<phase>]`` before ``pwl(...)``."""
    tokens = _PWL_TOKEN_RE.findall(prefix.strip())
    attrs: list[str] = []
    i = 0
    while i < len(tokens):
        kw = tokens[i].lower()
        if kw == "dc" and i + 1 < len(tokens):
            attrs.append(f"dc={_eval_pwl_token(tokens[i + 1], params)}")
            i += 2
        elif kw == "ac" and i + 1 < len(tokens):
            attrs.append(f"mag={_eval_pwl_token(tokens[i + 1], params)}")
            i += 2
            if i < len(tokens) and tokens[i].lower() not in ("dc", "ac"):
                attrs.append(f"phase={_eval_pwl_token(tokens[i], params)}")
                i += 1
        else:
            i += 1
    return attrs


def _prepare_psp103_alias_toml(rendered: Rendered, work_dir: Path) -> Path | None:
    """Alias ``psp103v4.osdi`` to a user-loaded ``psp103.osdi`` during ``lang=ngspice``.

    VACASK 0.4's CADNIP foreign parser automatically loads ``psp103v4.osdi`` from
    ``module_path_prefix``. If the corner deck already loaded a custom PSP103 OSDI
    module (e.g. IHP SG13G2's PSP 103.8 ``osdi/psp103.osdi``), both register device
    ``psp103va`` and collide unless ``psp103v4.osdi`` resolves to the same realpath.
    """
    if "circuit.cir" not in rendered.extra_files:
        return None
    target: Path | None = None
    candidates: list[tuple[str, Path]] = [(rendered.text, Path(work_dir))]
    for path in rendered.seed_files:
        p = Path(path)
        if p.suffix.lower() == ".sim" and p.is_file():
            try:
                candidates.append((p.read_text(encoding="utf-8", errors="replace"), p.parent))
            except OSError:
                pass
    for text, base in candidates:
        for match in _LOAD_PSP103_RE.finditer(text):
            raw = match.group(1)
            resolved = Path(raw) if Path(raw).is_absolute() else (base / raw)
            if resolved.is_file():
                target = resolved.resolve()
                break
        if target is not None:
            break
    if target is None:
        return None
    mod_dir = Path(work_dir) / "_mod"
    mod_dir.mkdir(parents=True, exist_ok=True)
    alias = mod_dir / "psp103v4.osdi"
    if alias.is_symlink() or alias.exists():
        alias.unlink()
    alias.symlink_to(target)
    toml_path = Path(work_dir) / "_vacask.toml"
    toml_path.write_text(f'[Paths]\nmodule_path_prefix = ["{mod_dir}"]\n', encoding="utf-8")
    return toml_path


def _sanitize_spice_for_vacask(
    tb_text: str, *, swept_sources: set[str], params: dict[str, float]
) -> tuple[str, list[str]]:
    """Lift SPICE PWL sources to native VACASK lines and unbind swept DC expressions."""
    out_lines: list[str] = []
    lifted: list[str] = []
    need_vsrc_model = False
    need_isrc_model = False

    for raw in tb_text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("*"):
            out_lines.append(raw)
            continue

        pwl_match = _SPICE_PWL_LINE_RE.match(raw)
        if pwl_match:
            name = pwl_match.group("name").lower()
            np_node = pwl_match.group("np").lower()
            nn_node = pwl_match.group("nn").lower()
            raw_pts = _PWL_TOKEN_RE.findall(pwl_match.group("pts").strip())
            nums = [_eval_pwl_token(tok, params) for tok in raw_pts]
            wave_expr = ", ".join(nums)
            prefix_attrs = _parse_pwl_prefix(pwl_match.group("prefix") or "", params)
            if name.startswith("v"):
                need_vsrc_model = True
                model = "_averif_pwl_vsrc"
            else:
                need_isrc_model = True
                model = "_averif_pwl_isrc"
            attr_str = f" {' '.join(prefix_attrs)}" if prefix_attrs else ""
            lifted.append(
                f'{name} ({np_node} {nn_node}) {model}{attr_str} type="pwl" wave=[{wave_expr}]'
            )
            out_lines.append(f"* lifted PWL source {name} to top.sim")
            continue

        if swept_sources:
            src_match = _SPICE_DC_SRC_RE.match(raw)
            if src_match and src_match.group("name").lower() in swept_sources:
                val = src_match.group("val")
                # Only rewrite if bound to an expression (quoted or containing non-numeric chars).
                is_expr = val.startswith(("'", "{")) or not _SPICE_NUM_RE.match(val)
                if is_expr:
                    out_lines.append(
                        f"{src_match.group('indent')}{src_match.group('name')} "
                        f"{src_match.group('np')} {src_match.group('nn')} 0{src_match.group('rest')}"
                    )
                    continue

        out_lines.append(raw)

    header: list[str] = []
    if need_vsrc_model:
        header.append("model _averif_pwl_vsrc vsource")
    if need_isrc_model:
        header.append("model _averif_pwl_isrc isource")
    return "\n".join(out_lines), [*header, *lifted]
_FATAL_LOG_MARKERS = (
    "fatal error",
    "cadnip_parsers",
    "foreign netlist support",
    "aborting",
    "simulation failed",
    "failed to converge",
    "timestep too small",
)


def resolve_vacask_binary(binary: str = "vacask") -> str:
    """Resolve vacask from an explicit path, PATH, or the active interpreter prefix."""
    if Path(binary).is_file():
        return str(Path(binary).resolve())
    found = shutil.which(binary)
    if found:
        return found
    candidate = Path(sys.prefix) / "bin" / "vacask"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate.resolve())
    return binary


def _binary_exists(binary: str) -> bool:
    return Path(binary).is_file() or shutil.which(binary) is not None


def probe_vacask(binary: str) -> tuple[str | None, bool]:
    """Return ``(version_string_or_None, has_cadnip_parsers)`` for a VACASK binary."""
    resolved = resolve_vacask_binary(binary)
    if not _binary_exists(resolved):
        return None, False
    version = _vacask_version(resolved)
    has_cadnip = _vacask_has_cadnip(resolved)
    return version, has_cadnip


def _vacask_version(binary: str) -> str | None:
    try:
        proc = subprocess.run(
            [binary, "--help"],
            capture_output=True,
            text=True,
            timeout=30,
            env=os.environ.copy(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in (proc.stdout or proc.stderr or "").splitlines():
        stripped = line.strip()
        if "vacask" in stripped.lower():
            return stripped
    return None


def _vacask_has_cadnip(binary: str) -> bool:
    cached = _CADNIP_CACHE.get(binary)
    if cached is not None:
        return cached
    supported = False
    try:
        proc = subprocess.run(
            [binary, "--help"],
            capture_output=True,
            text=True,
            timeout=30,
            env=os.environ.copy(),
            check=False,
        )
        help_text = f"{proc.stdout}\n{proc.stderr}".lower()
        if "cadnip foreign parsers" in help_text:
            _CADNIP_CACHE[binary] = True
            return True
    except (OSError, subprocess.TimeoutExpired):
        _CADNIP_CACHE[binary] = False
        return False
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "probe.cir").write_text("* probe\nR1 1 0 1k\nV1 1 0 DC 1\n.end\n", encoding="utf-8")
            deck = root / "top.sim"
            deck.write_text(
                'Probe\nground 0\ninclude "probe.cir" lang=ngspice\ncontrol\n  analysis op1 op\nendc\n',
                encoding="utf-8",
            )
            raw = root / "raw"
            raw.mkdir()
            proc = subprocess.run(
                [binary, "-qp", "-se", "-sp", "-o", str(raw), str(deck)],
                capture_output=True,
                text=True,
                timeout=30,
                env=os.environ.copy(),
                check=False,
            )
            text = f"{proc.stdout}\n{proc.stderr}".lower()
            supported = (
                proc.returncode == 0
                and "cadnip_parsers" not in text
                and any(raw.glob("*.raw"))
            )
    except (OSError, subprocess.TimeoutExpired):
        supported = False
    _CADNIP_CACHE[binary] = supported
    return supported


class VacaskSimulator:
    """VACASK adapter supporting native ``.sim`` decks and portable SPICE ``.cir`` decks."""

    name = "vacask"
    version_tag = VERSION_TAG

    def __init__(
        self,
        binary: str = "vacask",
        *,
        options: dict[str, Any] | None = None,
        num_threads: int | None = None,
        blas_threads: int | None = None,
        setup: str | Path | None = None,
        setup_dir: Path | None = None,
        timeout_s: int = DEFAULT_TIMEOUT_S,
    ):
        self.binary = resolve_vacask_binary(binary)
        self.timeout_s = timeout_s
        self.options: dict[str, str] = {
            str(key): str(val) for key, val in (options or {}).items()
        }
        self.num_threads = None if num_threads is None else max(1, int(num_threads))
        self.blas_threads = None if blas_threads is None else max(1, int(blas_threads))
        self.setup = str(setup or "").strip()
        self.setup_dir = Path(setup_dir).resolve() if setup_dir is not None else None
        self._cached_env: dict[str, str] | None = None

    def _sim_env(self) -> dict[str, str]:
        if not self.setup:
            return os.environ.copy()
        if self._cached_env is None:
            self._cached_env = load_setup_env(self.setup, base_dir=self.setup_dir)
        return dict(self._cached_env)

    def _resolve_in_env(self, env: dict[str, str]) -> str | None:
        return find_binary(self.binary, env)

    def version(self) -> str:
        try:
            env = self._sim_env()
        except RuntimeError:
            return "vacask-unknown"
        resolved = self._resolve_in_env(env)
        if not resolved:
            return "vacask-missing"
        ver = _vacask_version(resolved)
        return ver or "vacask"

    def has_cadnip(self) -> bool:
        try:
            env = self._sim_env()
        except RuntimeError:
            return False
        resolved = self._resolve_in_env(env)
        if not resolved:
            return False
        return _vacask_has_cadnip(resolved)

    def check_supported(self, request: SimRequest) -> None:
        if request.testbench.suffix.lower() == ".scs":
            raise RuntimeError(
                f"vacask cannot render Spectre-native testbench {request.testbench.name} "
                "(Spectre deck .scs); use --sim spectre or expect not_evaluated"
            )
        if request.analysis_template is not None and request.analysis_template.suffix.lower() == ".scs":
            raise RuntimeError(
                f"vacask cannot render Spectre-native analysis {request.analysis_template.name} "
                "(Spectre deck .scs); use --sim spectre or expect not_evaluated"
            )
        needs_spice = (
            request.testbench.suffix.lower() == ".cir"
            or request.netlist.suffix.lower() == ".cir"
            or (request.corner_file is not None and request.corner_file.suffix.lower() == ".cir")
        )
        if needs_spice and _binary_exists(self.binary) and not self.has_cadnip():
            raise RuntimeError(
                f"vacask binary ({self.binary}) was built without CADNIP_PARSERS=ON and cannot "
                f"include SPICE deck {request.testbench.name} via lang=ngspice; rebuild VACASK "
                "with -DCADNIP_PARSERS=ON or use a native .sim testbench"
            )

    def render(self, request: SimRequest) -> Rendered:
        self.check_supported(request)

        params = dict(request.params)
        temperature = (
            request.temperature if request.temperature is not None else params.get("temperature")
        )
        values = substitution_values(request, temperature)

        dut = Path(request.netlist).resolve()
        corner = Path(request.corner_file).resolve() if request.corner_file else None
        is_native_sim = request.testbench.suffix.lower() == ".sim"

        extra_files: dict[str, str] = {}
        deck_header: list[str] = [
            f"Generated by averif sim/vacask.py ({request.analysis})",
            "ground 0",
        ]

        osdi_files: list[Path] = []
        if corner is not None and corner.suffix.lower() == ".cir":
            osdi_files = _discover_osdi(corner)
            for osdi in osdi_files:
                deck_header.append(f'load "{osdi}"')

        if is_native_sim:
            tb_text = substitute(
                request.testbench.read_text(encoding="utf-8"),
                values,
                source=str(request.testbench),
            )
            if params:
                param_decl = " ".join(
                    f"{name}={format_compact(float(val))}" for name, val in sorted(params.items())
                )
                deck_header.append(f"parameters {param_decl}")
            if corner is not None:
                if corner.suffix.lower() == ".sim":
                    deck_header.append(f'include "{corner}"')
                else:
                    deck_header.append(f'include "{corner}" lang=ngspice')
            if dut.suffix.lower() == ".sim":
                deck_header.append(f'include "{dut}"')
            else:
                deck_header.append(f'include "{dut}" lang=ngspice')
            deck_header.extend(["", tb_text.rstrip()])
            analysis_kind, analysis_lines = _native_analysis_block(request, values)
            lowercase_ids = False
        else:
            tb_text = substitute(
                request.testbench.read_text(encoding="utf-8"),
                values,
                source=str(request.testbench),
            )
            if corner is not None and corner.suffix.lower() == ".sim":
                deck_header.append(f'include "{corner}"')

            analysis_kind, analysis_lines = _spice_analysis_block(request, values)
            lowercase_ids = True

            # Work around two VACASK 0.4 `lang=ngspice` quirks without mutating
            # the user's portable `.cir` files:
            # 1) `pwl(t0 v0 t1 v1 ...)` is emitted as space-separated `wave=[...]`
            #    without commas by VACASK 0.4's foreign parser; lift PWL sources
            #    into native `vsource`/`isource` lines in `top.sim`.
            # 2) `sweep instance="<src>" parameter="dc"` refuses sources whose
            #    DC value is bound to a `.param` expression (e.g. `'vcm+vos/2'`);
            #    pin the swept source's DC literal to `0` in `circuit.cir` since
            #    the sweep controls it.
            swept_sources = _dc_swept_sources(analysis_lines) if analysis_kind == "dc" else set()
            tb_sanitized, lifted_pwl = _sanitize_spice_for_vacask(
                tb_text, swept_sources=swept_sources, params=params
            )

            cir_lines = [
                "* Auxiliary SPICE circuit generated by averif sim/vacask.py",
            ]
            if params:
                param_decl = " ".join(
                    f"{name}={format_compact(float(val))}" for name, val in sorted(params.items())
                )
                cir_lines.append(f".param {param_decl}")
            if corner is not None and corner.suffix.lower() != ".sim":
                cir_lines.extend(_absolutize_spice_corner(corner))
            cir_lines.append(f'.include "{dut}"')
            cir_lines.append("")
            cir_lines.append(tb_sanitized.rstrip())
            cir_lines.append(".end")
            extra_files["circuit.cir"] = "\n".join(cir_lines) + "\n"
            deck_header.append('include "circuit.cir" lang=ngspice')
            if lifted_pwl:
                deck_header.extend(lifted_pwl)

        control_lines = self._build_control_block(
            request=request,
            analysis_kind=analysis_kind,
            analysis_lines=analysis_lines,
            temperature=temperature,
            lowercase_ids=lowercase_ids,
        )

        text = "\n".join([*deck_header, "", *control_lines]) + "\n"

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
            filename="top.sim",
            seed_files=seed,
            search_paths=search_paths,
            extra_files=extra_files,
        )

    def _build_control_block(
        self,
        *,
        request: SimRequest,
        analysis_kind: str,
        analysis_lines: list[str],
        temperature: float | None,
        lowercase_ids: bool,
    ) -> list[str]:
        lines: list[str] = ["control", "  abort always"]

        opt_parts: list[str] = []
        if temperature is not None:
            opt_parts.append(f"temp={float(temperature):.6g}")
        for key, val in sorted(self.options.items()):
            opt_parts.append(f"{key}={val}")
        if opt_parts:
            lines.append("  options " + " ".join(opt_parts))

        if analysis_kind not in ("noise", "acstb"):
            if wants_save_all(request.save):
                lines.append("  save default")
            else:
                require_save_list(request.save, simulator="vacask")
                save_exprs = [
                    _save_expr(
                        request.resolved.get(token, token),
                        analysis_kind=analysis_kind,
                        lowercase=lowercase_ids,
                    )
                    for token in request.save
                ]
                seen: set[str] = set()
                unique: list[str] = []
                for expr in save_exprs:
                    key = expr.lower()
                    if key not in seen:
                        seen.add(key)
                        unique.append(expr)
                lines.append("  save " + " ".join(unique))

        if request.mc is not None:
            sample = max(int(request.mc), 1)
            seed = (int(request.mc_seed) + sample) if request.mc_seed is not None else sample
            lines.append(f"  mc mc1 samples=1 seed={seed} lh=0")
            for a_line in analysis_lines:
                lines.append(f"    {a_line}")
            lines.append("  endmc")
        else:
            for a_line in analysis_lines:
                lines.append(f"  {a_line}")
            if analysis_kind == "op":
                lines.append("  print hierarchy")

        lines.append("endc")
        return lines

    def run(self, rendered: Rendered, work_dir: Path) -> dict[str, Any]:
        deck_path, raw_dir = prepare_work_dir(rendered, work_dir)
        try:
            env = self._sim_env()
        except RuntimeError as exc:
            return {
                "ok": False,
                "returncode": 1,
                "log": f"vacask: {exc}",
                "raw_dir": raw_dir,
            }
        resolved = self._resolve_in_env(env)
        if not resolved:
            return {
                "ok": False,
                "returncode": 127,
                "log": f"{self.binary} not found (install vacask on PATH or set [simulator.vacask].binary)",
                "raw_dir": raw_dir,
            }

        extra_toml = _prepare_psp103_alias_toml(rendered, Path(work_dir))
        cmd = [resolved, "-qp", "-se", "-sp", "-o", str(raw_dir)]
        if extra_toml is not None:
            cmd.extend(["--extra-tomlfile", str(extra_toml)])
        if self.num_threads is not None:
            cmd.extend(["-n", str(self.num_threads)])
        if self.blas_threads is not None:
            cmd.extend(["-b", str(self.blas_threads)])
        cmd.append(str(deck_path))

        returncode, log = run_sim_process(
            cmd, work_dir=Path(work_dir), env=env, timeout=self.timeout_s or None
        )
        (Path(work_dir) / "sim.log").write_text(log, encoding="utf-8")

        if returncode == 124 and "timed out" in log.lower():
            return {
                "ok": False,
                "returncode": 124,
                "log": f"vacask {log}",
                "raw_dir": raw_dir,
            }

        raw_files = sorted(raw_dir.glob("*.raw"))
        log_l = log.lower()
        fatal = any(marker in log_l for marker in _FATAL_LOG_MARKERS)
        ok = returncode == 0 and bool(raw_files) and not fatal

        # For standalone OP analyses, dump OSDI transistor output variables into
        # raw/oppoint.txt using the elaborated instance paths printed by `print hierarchy`.
        if ok and _should_collect_oppoint(rendered.text, raw_files):
            self._collect_oppoint(
                rendered, work_dir, raw_dir, log, env, binary=resolved, extra_toml=extra_toml
            )

        return {
            "ok": ok,
            "returncode": returncode,
            "log": log,
            "raw_dir": raw_dir,
            "analyses": {path.stem: str(path) for path in raw_files},
        }

    def _collect_oppoint(
        self,
        rendered: Rendered,
        work_dir: Path,
        raw_dir: Path,
        log: str,
        env: dict[str, str],
        *,
        binary: str | None = None,
        extra_toml: Path | None = None,
    ) -> None:
        instances = parse_vacask_hierarchy_mos(log)
        if not instances:
            return
        quoted = ", ".join(f'"{name}"' for name in instances)
        op_deck_text = rendered.text.replace(
            "  print hierarchy",
            f"  print instance({quoted})",
            1,
        )
        if op_deck_text == rendered.text:
            return
        op_deck = Path(work_dir) / "_oppoint.sim"
        op_deck.write_text(op_deck_text, encoding="utf-8")
        cmd = [binary or self.binary, "-qp", "-se", "-sp", "--no-output"]
        if extra_toml is not None:
            cmd.extend(["--extra-tomlfile", str(extra_toml)])
        if self.num_threads is not None:
            cmd.extend(["-n", str(self.num_threads)])
        if self.blas_threads is not None:
            cmd.extend(["-b", str(self.blas_threads)])
        cmd.append(str(op_deck))
        rc, op_log = run_sim_process(
            cmd, work_dir=Path(work_dir), env=env, timeout=self.timeout_s or None
        )
        if rc == 0 and op_log:
            (raw_dir / "oppoint.txt").write_text(op_log, encoding="utf-8")

    def list_signals(self, raw_dir: Path) -> list[str]:
        parsed = read_raw(_select_raw_path(Path(raw_dir)))
        signals = _augment_signals(parsed["signals"])
        return sorted(signals, key=str.lower)

    def dataset(
        self, raw_dir: Path, save: tuple[str, ...], resolved: dict[str, str]
    ) -> dict[str, Wave]:
        path = _select_raw_path(Path(raw_dir))
        parsed = read_raw(path)
        x = parsed["x"]
        signals = _augment_signals(parsed["signals"])
        phases = _augment_phases(parsed["phase_deg"], parsed["signals"])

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
        return parse_vacask_instances(path.read_text(encoding="utf-8", errors="replace"))


def _should_collect_oppoint(deck_text: str, raw_files: list[Path]) -> bool:
    return "print hierarchy" in deck_text and any(
        p.stem == "op1" or p.stem.endswith(".op1") for p in raw_files
    )


def _augment_signals(raw_signals: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Add normalized aliases for VACASK noise (V/sqrt(Hz)) and acstb (`loopGain`)."""
    signals = dict(raw_signals)
    lower = {k.lower(): k for k in signals}
    if "onoise" in lower and "onoise_spectrum" not in lower:
        onoise = np.asarray(signals[lower["onoise"]], dtype=float)
        signals["onoise_spectrum"] = np.sqrt(np.maximum(onoise, 0.0))
        if "gain" in lower and "inoise_spectrum" not in lower:
            gain = np.asarray(signals[lower["gain"]], dtype=float)
            signals["inoise_spectrum"] = np.sqrt(
                np.maximum(onoise / np.maximum(gain, 1e-300), 0.0)
            )
    if "w" in lower and "loopgain" not in lower:
        signals["loopGain"] = signals[lower["w"]]
    return signals


def _augment_phases(
    raw_phases: dict[str, np.ndarray], raw_signals: dict[str, np.ndarray]
) -> dict[str, np.ndarray]:
    phases = dict(raw_phases)
    lower_p = {k.lower(): k for k in phases}
    if "w" in lower_p and "loopgain" not in lower_p:
        phases["loopGain"] = phases[lower_p["w"]]
    return phases


def _select_raw_path(raw_dir: Path) -> Path:
    raw_files = sorted(raw_dir.glob("*.raw"))
    if not raw_files:
        raise FileNotFoundError(f"no .raw files under {raw_dir}")
    # Prefer non-.op companion files (e.g. ac1.raw over ac1.op.raw).
    primary = [p for p in raw_files if not p.name.endswith(".op.raw")]
    candidates = primary or raw_files
    for preferred in ("ac1.raw", "stb1.raw", "noise1.raw", "tran1.raw", "dc1.raw", "op1.raw"):
        for path in candidates:
            if path.name == preferred or path.name.endswith(f".{preferred}"):
                return path
    return candidates[0]


def _parse_spice_number(token: str) -> float:
    """Parse a SPICE numeric token (where both m and M mean milli, meg means 1e6)."""
    match = _SPICE_NUM_RE.match(token)
    if not match:
        raise RuntimeError(f"vacask adapter: cannot parse SPICE number {token!r}")
    base = float(match.group(1))
    suffix = (match.group(2) or "").lower()
    return base * _SPICE_SCALES.get(suffix, 1.0)


def _fmt_num(value: float) -> str:
    return f"{float(value):.12g}"


def _native_analysis_block(request: SimRequest, values: dict[str, str]) -> tuple[str, list[str]]:
    template = request.analysis_template
    if template is not None and template.is_file() and template.suffix.lower() == ".sim":
        text = substitute(template.read_text(encoding="utf-8"), values, source=str(template))
        lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("//")]
        kind = _classify_sim_analysis(text)
        return kind, lines
    if request.analysis in ("dcop", "dc", "op"):
        return "op", ["analysis op1 op"]
    raise RuntimeError(
        f"vacask adapter: no analysis template for {request.analysis!r}; "
        f"provide analyses/{request.analysis}.sim in the project"
    )


def _classify_sim_analysis(text: str) -> str:
    match = _SIM_ANALYSIS_RE.search(text)
    if not match:
        return "op"
    kind = match.group("kind").lower()
    if kind == "op" and _SIM_SWEEP_RE.search(text):
        return "dc"
    return kind


def _spice_analysis_block(request: SimRequest, values: dict[str, str]) -> tuple[str, list[str]]:
    template = request.analysis_template
    if template is not None and template.is_file() and template.suffix.lower() == ".cir":
        text = substitute(template.read_text(encoding="utf-8"), values, source=str(template))
        return translate_spice_analysis(text)
    if request.analysis in ("dcop", "dc", "op"):
        return "op", ["analysis op1 op"]
    raise RuntimeError(
        f"vacask adapter: no analysis template for {request.analysis!r}; "
        f"provide analyses/{request.analysis}.cir or analyses/{request.analysis}.sim"
    )


def translate_spice_analysis(text: str) -> tuple[str, list[str]]:
    """Translate a SPICE ``.op`` / ``.dc`` / ``.ac`` / ``.tran`` / ``.noise`` block to VACASK."""
    logical_lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        if line.startswith("+") and logical_lines:
            logical_lines[-1] = logical_lines[-1] + " " + line[1:].strip()
        else:
            logical_lines.append(line)

    for line in logical_lines:
        lower = line.lower()
        if lower == ".op" or lower.startswith(".op "):
            return "op", ["analysis op1 op"]

        if lower.startswith(".dc "):
            tokens = line.split()[1:]
            if len(tokens) < 4:
                raise RuntimeError(f"vacask adapter: malformed .dc statement: {line!r}")
            sweeps: list[str] = []
            idx = 0
            sweep_num = 1
            while idx + 3 < len(tokens):
                src = tokens[idx].lower()
                start = _fmt_num(_parse_spice_number(tokens[idx + 1]))
                stop = _fmt_num(_parse_spice_number(tokens[idx + 2]))
                step = _fmt_num(_parse_spice_number(tokens[idx + 3]))
                sname = "dc_sweep" if sweep_num == 1 else f"dc_sweep{sweep_num}"
                sweeps.append(
                    f'sweep {sname} instance="{src}" parameter="dc" from={start} to={stop} step={step}'
                )
                idx += 4
                sweep_num += 1
            sweeps.append("  analysis dc1 op")
            return "dc", sweeps

        if lower.startswith(".ac "):
            tokens = line.split()[1:]
            if len(tokens) < 4:
                raise RuntimeError(f"vacask adapter: malformed .ac statement: {line!r}")
            mode = tokens[0].lower()
            if mode not in ("dec", "oct", "lin"):
                raise RuntimeError(f"vacask adapter: unsupported .ac sweep mode {mode!r}")
            pts_val = int(round(_parse_spice_number(tokens[1])))
            if mode == "lin":
                pts_val = max(1, pts_val - 1)
            fstart = _fmt_num(_parse_spice_number(tokens[2]))
            fstop = _fmt_num(_parse_spice_number(tokens[3]))
            return "ac", [
                f'analysis ac1 ac from={fstart} to={fstop} mode="{mode}" points={pts_val}'
            ]

        if lower.startswith(".tran "):
            tokens = line.split()[1:]
            uic = any(tok.lower() == "uic" for tok in tokens)
            num_tokens = [tok for tok in tokens if tok.lower() != "uic"]
            if len(num_tokens) < 2:
                raise RuntimeError(f"vacask adapter: malformed .tran statement: {line!r}")
            step = _fmt_num(_parse_spice_number(num_tokens[0]))
            stop = _fmt_num(_parse_spice_number(num_tokens[1]))
            parts = [f"analysis tran1 tran step={step} stop={stop}"]
            if len(num_tokens) >= 3:
                start = _fmt_num(_parse_spice_number(num_tokens[2]))
                parts.append(f"start={start}")
            if len(num_tokens) >= 4:
                maxstep = _fmt_num(_parse_spice_number(num_tokens[3]))
                parts.append(f"maxstep={maxstep}")
            if uic:
                parts.append('icmode="uic"')
            return "tran", [" ".join(parts)]

        if lower.startswith(".noise "):
            # .noise v(out[, ref]) in_src dec|oct|lin pts fstart fstop
            match = re.match(
                r"""(?ix)^\.noise\s+v\(\s*(?P<out>[^,\s)]+)(?:\s*,\s*(?P<ref>[^)\s]+))?\s*\)\s+
                (?P<src>\S+)\s+(?P<mode>dec|oct|lin)\s+(?P<pts>\S+)\s+(?P<fstart>\S+)\s+(?P<fstop>\S+)""",
                line,
            )
            if not match:
                raise RuntimeError(f"vacask adapter: malformed .noise statement: {line!r}")
            out_node = match.group("out").lower()
            ref_node = match.group("ref")
            if ref_node:
                out_expr = f'["{out_node}", "{ref_node.lower()}"]'
            else:
                out_expr = f'"{out_node}"'
            in_src = match.group("src").lower()
            mode = match.group("mode").lower()
            pts_val = int(round(_parse_spice_number(match.group("pts"))))
            if mode == "lin":
                pts_val = max(1, pts_val - 1)
            fstart = _fmt_num(_parse_spice_number(match.group("fstart")))
            fstop = _fmt_num(_parse_spice_number(match.group("fstop")))
            return "noise", [
                f'analysis noise1 noise out={out_expr} in="{in_src}" '
                f'from={fstart} to={fstop} mode="{mode}" points={pts_val}'
            ]

    raise RuntimeError(f"vacask adapter: no recognized SPICE analysis directive in {text!r}")


def _quote_ident(name: str) -> str:
    if any(ch in name for ch in (":", "(", ")", " ", ".")):
        return f"'{name}'"
    return name


def _save_expr(net: str, *, analysis_kind: str, lowercase: bool) -> str:
    """Map averif signal/role tokens to VACASK save directives."""
    is_ac = analysis_kind == "ac"
    v_fn = "dv" if is_ac else "v"
    i_fn = "di" if is_ac else "i"

    raw = net.strip()
    lower = raw.lower()
    if lower.startswith(("v(", "i(", "dv(", "di(")) and raw.endswith(")"):
        fn, inner = raw.split("(", 1)
        inner = inner[:-1].strip()
        if lowercase:
            inner = inner.lower()
        is_curr = fn.lower() in ("i", "di")
        target_fn = i_fn if is_curr else v_fn
        return f"{target_fn}({_quote_ident(inner)})"

    if lower.endswith("#branch"):
        inst = raw[:-7]
        if lowercase:
            inst = inst.lower()
        return f"{i_fn}({_quote_ident(inst)})"

    if ":flow(" in lower:
        inst = raw.split(":", 1)[0]
        if lowercase:
            inst = inst.lower()
        return f"{i_fn}({_quote_ident(inst)})"

    if ":" in raw:
        name, port = raw.rsplit(":", 1)
        if port.lower() in {"p", "i", "plus", "branch"}:
            if lowercase:
                name = name.lower()
            return f"{i_fn}({_quote_ident(name)})"
        node = raw.lower() if lowercase else raw
        return f"{v_fn}({_quote_ident(node)})"

    node = raw.lower() if lowercase else raw
    return f"{v_fn}({_quote_ident(node)})"


def _aliases(net: str) -> list[str]:
    names = [net]
    lower = net.lower()
    if lower in {"loopgain", "loop_gain"}:
        names.extend(["loopGain", "w", "wf"])
    if lower == "onoise_spectrum":
        names.extend(["onoise_spectrum"])
    if lower == "inoise_spectrum":
        names.extend(["inoise_spectrum"])
    if ":" in net and ":flow(" not in lower:
        name, port = net.rsplit(":", 1)
        if port.lower() in {"p", "i", "plus", "branch"}:
            names.extend(
                [
                    f"{name}:flow(br)",
                    f"{name.lower()}:flow(br)",
                    f"i({name})",
                    f"i({name.lower()})",
                    f"{name}#branch",
                    f"{name.lower()}#branch",
                ]
            )
    if lower.startswith("i(") and net.endswith(")"):
        inst = net[2:-1].strip()
        names.extend(
            [
                f"{inst}:flow(br)",
                f"{inst.lower()}:flow(br)",
                f"{inst}#branch",
                f"{inst.lower()}#branch",
            ]
        )
    if lower.endswith("#branch"):
        inst = net[:-7]
        names.extend([f"{inst}:flow(br)", f"{inst.lower()}:flow(br)"])
    if lower.startswith("v(") and net.endswith(")"):
        inner = net[2:-1].strip()
        names.extend([inner, inner.lower(), f"v({inner})", f"v({inner.lower()})"])
    elif not lower.startswith("i("):
        names.extend([net.lower(), f"v({net})", f"v({net.lower()})"])
    return names


def _absolutize_spice_corner(corner: Path) -> list[str]:
    """Emit SPICE corner lines with absolute `.lib` / `.include` paths."""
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


_MOS_DEVICE_HINTS = ("mos", "psp", "bsim", "ekv", "hisim", "fet", "sg13_lv_", "sg13_hv_")
_HIER_INST_RE = re.compile(
    r"""^\s*(?P<name>[A-Za-z0-9_.:$-]+)\s+\(model=(?P<model>[^,)]+),\s*device=(?P<device>[^)]+)\)\s*$"""
)


def parse_vacask_hierarchy_mos(text: str) -> list[str]:
    """Extract MOS primitive instance paths from VACASK ``print hierarchy`` output."""
    found: list[str] = []
    seen: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("model "):
            continue
        match = _HIER_INST_RE.match(line)
        if not match:
            continue
        device = match.group("device").strip().lower()
        model = match.group("model").strip().lower()
        if device == "__hierarchical__":
            continue
        if not any(hint in device or hint in model for hint in _MOS_DEVICE_HINTS):
            continue
        name = match.group("name").strip()
        if name and name not in seen:
            seen.add(name)
            found.append(name)
    return found


_OSDI_INST_HEADER_RE = re.compile(
    r"""(?i)^(?:osdi\s+device\s+)?instance\s+(?P<name>\S+)\s+of\s+model\s+(?P<model>\S+)"""
)
_OUTVAR_LINE_RE = re.compile(
    r"""^\s*(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?P<val>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\b"""
)


def parse_vacask_instances(text: str) -> OpPoint:
    """Parse VACASK ``print instance(...)`` output into an ``OpPoint``."""
    devices: dict[str, DeviceOp] = {}
    current_name: str | None = None
    current_model = ""
    current_hint = ""
    current_params: dict[str, float] = {}
    in_outvars = False

    def _flush() -> None:
        if not current_name or not current_params:
            return
        # Convert VACASK `:` hierarchy separator to `.` for canonical_device_name.
        dotted = current_name.replace(":", ".")
        dev = normalize_mos_op(dotted, current_model, current_params, hint=current_hint)
        if dev is None:
            return
        key = dev.name if dev.name not in devices else dev.raw_name
        devices[key] = dev

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        header = _OSDI_INST_HEADER_RE.match(stripped)
        if header and not raw_line.startswith(" "):
            _flush()
            current_name = header.group("name").strip("'\"")
            current_model = header.group("model").strip()
            current_hint = stripped
            current_params = {}
            in_outvars = False
            continue
        if current_name is None:
            continue
        low = stripped.lower()
        if low.startswith("output variables:"):
            in_outvars = True
            continue
        if low.startswith(("parameters:", "terminals:", "collapsed node pairs:", "nodes:")):
            in_outvars = False
            continue
        if in_outvars:
            m = _OUTVAR_LINE_RE.match(stripped)
            if m:
                try:
                    current_params[m.group("key").lower()] = float(m.group("val"))
                except ValueError:
                    pass

    _flush()
    return OpPoint(devices)


def get_simulator(
    binary: str = "vacask",
    *,
    options: dict[str, Any] | None = None,
    num_threads: int | None = None,
    blas_threads: int | None = None,
) -> VacaskSimulator:
    return VacaskSimulator(
        binary=binary,
        options=options,
        num_threads=num_threads,
        blas_threads=blas_threads,
    )
