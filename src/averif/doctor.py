"""Report the tools a project needs, and the command that fixes each gap."""

from __future__ import annotations

import importlib
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

_OSDI_NAMES = ("psp103.osdi", "psp103_nqs.osdi")
_RNL_FIX = (
    "optional, used for schematics. Install with: "
    "curl -fsSL https://github.com/rich-netlist/rnl/releases/latest/download/"
    "rnl-x86_64-unknown-linux-musl.tar.gz | tar -xz -C ./venv/bin rnl"
)
_OSDI_FIX = (
    "optional, only the IHP examples need it. Compile with openvaf-r:\n"
    "  mkdir -p examples/pdk/ihp_sg13g2/osdi\n"
    "  openvaf-r -D__NGSPICE__ --target_cpu generic "
    "-o examples/pdk/ihp_sg13g2/osdi/psp103.osdi "
    "examples/pdk/ihp_sg13g2/verilog-a/psp103/psp103.va\n"
    "  openvaf-r -D__NGSPICE__ --target_cpu generic "
    "-o examples/pdk/ihp_sg13g2/osdi/psp103_nqs.osdi "
    "examples/pdk/ihp_sg13g2/verilog-a/psp103/psp103_nqs.va\n"
    "  openvaf-r is in https://github.com/iic-jku/iic-osic-tools."
)


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str
    fix: str = ""


def collect_checks(
    *,
    which=shutil.which,
    environ: dict[str, str] | None = None,
    cwd: Path | None = None,
    importer=importlib.import_module,
    probe_ngspice=None,
) -> list[Check]:
    """One check per tool. ``FAIL`` is a missing ngspice or matplotlib.

    ``probe_ngspice(binary)`` returns ``(major_version or None, has_osdi)``.
    """
    env = os.environ if environ is None else environ
    root = Path.cwd() if cwd is None else Path(cwd)
    probe = _probe_ngspice if probe_ngspice is None else probe_ngspice
    binary = which("ngspice")
    checks = [
        _ngspice(binary, probe),
        _spectre(which("spectre"), env),
        _rnl(which("rnl")),
        _matplotlib(importer),
        _osdi(env, root),
    ]
    return checks


def doctor_exit(checks: list[Check]) -> int:
    return 1 if any(item.status == "FAIL" for item in checks) else 0


def format_doctor(checks: list[Check]) -> str:
    lines: list[str] = []
    for item in checks:
        lines.append(f"{item.name}: {item.status}  {item.detail}")
        if item.fix:
            lines.append("  fix: " + item.fix.replace("\n", "\n       "))
    return "\n".join(lines)


def _probe_ngspice(binary: str) -> tuple[int | None, bool]:
    return _ngspice_version(binary), _ngspice_has_osdi(binary)


def _ngspice(binary: str | None, probe) -> Check:
    if not binary:
        return Check(
            "ngspice",
            "FAIL",
            "not on PATH",
            "Install ngspice 42 or newer (the RC hello world needs it; OSDI needs it too).",
        )
    version, osdi = probe(binary)
    osdi_text = "yes" if osdi else "no"
    detail = f"{version or 'unknown'} ({binary}), OSDI: {osdi_text}"
    fix = ""
    status = "OK"
    if version is not None and version < 42:
        status = "WARN"
        fix = "Install ngspice 42 or newer."
    elif not osdi:
        status = "WARN"
        fix = "This ngspice has no pre_osdi command. Install a build with OSDI for Verilog-A PDKs."
    return Check("ngspice", status, detail, fix)


def _spectre(binary: str | None, env: dict[str, str]) -> Check:
    if not binary:
        return Check(
            "spectre",
            "WARN",
            "not on PATH",
            "optional. Install Spectre and put it on PATH.",
        )
    return Check("spectre", "OK", f"{binary} found on PATH")


def _rnl(binary: str | None) -> Check:
    if not binary:
        return Check("rnl", "WARN", "not on PATH", _RNL_FIX)
    return Check("rnl", "OK", binary)


def _matplotlib(importer) -> Check:
    try:
        importer("matplotlib")
    except ImportError:
        return Check("matplotlib", "FAIL", "not installed", "pip install matplotlib")
    return Check("matplotlib", "OK", "importable")


def _osdi(env: dict[str, str], cwd: Path) -> Check:
    found = _osdi_dir(env, cwd)
    if found is not None and found.is_dir() and any(found.glob("*.osdi")):
        return Check("osdi", "OK", str(found))
    missing = found if found is not None else _pdk_osdi(cwd)
    where = str(missing) if missing is not None else "AVERIF_OSDI_DIR or examples/pdk/ihp_sg13g2/osdi"
    return Check("osdi", "WARN", f"missing {where} (not needed for the RC hello world)", _OSDI_FIX)


def _osdi_dir(env: dict[str, str], cwd: Path) -> Path | None:
    raw = env.get("AVERIF_OSDI_DIR")
    if raw:
        return Path(raw).expanduser()
    return _pdk_osdi(cwd)


def _pdk_osdi(cwd: Path) -> Path | None:
    for directory in [cwd, *cwd.parents]:
        candidate = directory / "examples" / "pdk" / "ihp_sg13g2" / "osdi"
        if (directory / "examples" / "pdk" / "ihp_sg13g2").is_dir():
            return candidate
    return None


def _ngspice_version(binary: str) -> int | None:
    try:
        proc = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = f"{proc.stdout}\n{proc.stderr}"
    match = re.search(r"ngspice-(\d+)", text)
    if match is None:
        return None
    return int(match.group(1))


_PROBE_DONE = "AVERIF_PROBE_DONE"
_NO_OSDI = "pre_osdi: no such command"


def _ngspice_has_osdi(binary: str) -> bool:
    """True when the probe ran to its end marker and ngspice knew `pre_osdi`."""
    script = f"* probe\n.control\npre_osdi\necho {_PROBE_DONE}\nquit\n.endc\n.end\n"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            deck = Path(tmp) / "probe.cir"
            deck.write_text(script, encoding="utf-8")
            proc = subprocess.run(
                [binary, "-b", "-o", str(Path(tmp) / "log"), str(deck)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            log = (Path(tmp) / "log").read_text(encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return False
    text = f"{log}\n{proc.stdout}\n{proc.stderr}"
    return _PROBE_DONE in text and _NO_OSDI not in text
