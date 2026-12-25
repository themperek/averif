#!/usr/bin/env python3
"""Generate self-contained VACASK corner decks ``tt.sim`` / ``ss.sim`` / ``ff.sim`` / ``mc.sim``.

Reads the vendored Open-PDK files under ``upstream/xyce/`` and loads the locally
compiled ``osdi/psp103.osdi`` (zero dependency on any external PDK installation).

Regenerate:
  ./.venv/bin/python examples/pdk/ihp_sg13g2/scripts/gen_vacask_corners.py
"""

from __future__ import annotations

import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
XYCE = ROOT / "upstream" / "xyce"

SKIP_PARAMS = {"munqso", "swnqs", "level"}

SAFE = {
    "pre_layout": 1.0,
    "rfmode": 0.0,
    "m": 1.0,
    "ng": 1.0,
    "l": 0.13e-6,
    "w": 1e-6,
}

# Local mismatch 1-sigma values from models/sg13g2_moslv_mismatch.lib.
MISMATCH_LOCAL = {
    "nmos": {
        "delvto": 0.0039,
        "factuo": 0.005,
        "dw": 4e-9,
        "dl": 2e-9,
    },
    "pmos": {
        "delvto": 0.0022,
        "factuo": 0.0033,
        "dw": 4e-9,
        "dl": 2e-9,
    },
}

# MIM capacitor (models/capacitors_cmim*.lib): area + perimeter, 1 %/sqrt(um^2) mismatch.
CMIM_AREA = 1.5e-15  # F/um^2
CMIM_PERIM = 40e-18  # F/um
CMIM_C = f"({CMIM_AREA:g}*(l/sf)*(w/sf) + {CMIM_PERIM:g}*2*((l/sf)+(w/sf)))"


def corner_params(text: str, section: str) -> dict[str, float]:
    m = re.search(rf"\.LIB\s+{section}\s*\n(.*?)\.ENDL\s+{section}", text, re.S | re.I)
    if not m:
        raise SystemExit(f"missing corner section {section}")
    out: dict[str, float] = {}
    for line in m.group(1).splitlines():
        mm = re.match(r"\s*\.param\s+(\S+)\s*=\s*(\S+)", line, re.I)
        if mm:
            out[mm.group(1)] = float(mm.group(2))
    return out


def parse_models(text: str) -> dict[str, dict[str, str]]:
    model_re = re.compile(r"^\.model\s+(\S+)\s+(\S+)(.*?)(?=^\.model\s|\Z)", re.S | re.M | re.I)
    models: dict[str, dict[str, str]] = {}
    for m in model_re.finditer(text):
        name, body = m.group(1), m.group(3)
        flat = " ".join(
            line.lstrip("+").strip()
            for line in body.splitlines()
            if line.strip() and not line.strip().startswith("*")
        )
        params: dict[str, str] = {}
        for mm in re.finditer(r"(\w+)\s*=\s*('(?:\\'|[^'])*'|[^\s]+)", flat):
            key, val = mm.group(1), mm.group(2)
            if val.startswith("'") and val.endswith("'"):
                val = val[1:-1]
            params[key] = val.strip()
        models[name] = params
    return models


def _ternary(expr: str) -> str:
    pattern = re.compile(r"\(([^()?]+)\?([^:]+):([^)]+)\)")
    prev = None
    while prev != expr:
        prev = expr
        expr = pattern.sub(r"((\1) and (\2) or (\3))", expr)
    pattern2 = re.compile(r"([^()\s?:]+)\s*\?\s*([^:]+?)\s*:\s*([^)\s]+)")
    prev = None
    while prev != expr:
        prev = expr
        expr = pattern2.sub(r"((\1) and (\2) or (\3))", expr)
    return expr


def eval_expr(expr: str, env: dict[str, float]) -> float:
    s = expr.strip().replace("&&", " and ").replace("||", " or ")
    s = _ternary(s)
    local = dict(SAFE)
    local.update(env)
    local["sqrt"] = math.sqrt
    return float(eval(s, {"__builtins__": {}}, local))


def needs_eval(raw: str) -> bool:
    if any(ch.isalpha() for ch in raw):
        return True
    return any(op in raw for op in ("?", "*", "/", "+")) or ("-" in raw.lstrip("-"))


def _wrap_model_card(mname: str, evaluated: list[tuple[str, float]]) -> list[str]:
    parts: list[str] = []
    for k, v in evaluated:
        key = k.lower()
        if key == "type":
            parts.append(f"type={int(v)}")
        else:
            parts.append(f"{key}={v:.8g}")
    lines = [f"model {mname} psp103va ("]
    chunk = "  "
    for p in parts:
        if len(chunk) + len(p) + 1 > 98:
            lines.append(chunk.rstrip())
            chunk = "  " + p + " "
        else:
            chunk += p + " "
    if chunk.strip():
        lines.append(chunk.rstrip())
    lines.append(")")
    return lines


def _mos_subckt(device: str, model: str, *, mismatch: bool) -> list[str]:
    l_def = "0.34u" if device == "nmos" else "0.28u"
    if not mismatch:
        return [
            f"subckt sg13_lv_{device} (d g s b)",
            f"  parameters w=0.35u l={l_def} ng=1 m=1 mm_ok=0 as=0 ad=0 pd=0 ps=0 trise=0 z1=0.34e-6 z2=0.38e-6 wmin=0.15e-6 rfmode=0 pre_layout=1 $mfactor=1",
            f"  parameters w_f=max(w/ng, wmin)",
            f"  parameters as_eff=(as <= 1e-50 ? w_f*(z1+((ng-1)/2)*z2) : as)",
            f"  parameters ad_eff=(ad <= 1e-50 ? w_f*(z1+((ng-1)/2)*z2) : ad)",
            f"  parameters ps_eff=(ps <= 1e-50 ? 2*(w_f*((ng-1)/2+1)+z1+(ng-1)/2*z2) : ps)",
            f"  parameters pd_eff=(pd <= 1e-50 ? 2*(w_f*((ng-1)/2+1)+z1+(ng-1)/2*z2) : pd)",
            f"  nsg13_lv_{device} (d g s b) {model} w=w l=l nf=ng mult=m as=as_eff ad=ad_eff ps=ps_eff pd=pd_eff dta=trise ngcon=2 delvto=0 factuo=1 $mfactor=$mfactor",
            "ends",
            "",
        ]
    mm = MISMATCH_LOCAL[device]
    area = "sqrt(m*$mfactor*l*w*1e12)"
    return [
        f"subckt sg13_lv_{device} (d g s b)",
        f"  parameters w=0.35u l={l_def} ng=1 m=1 mm_ok=1 as=0 ad=0 pd=0 ps=0 trise=0 z1=0.34e-6 z2=0.38e-6 wmin=0.15e-6 rfmode=0 pre_layout=1 $mfactor=1",
        f"  parameters w_mm=agauss(w, {mm['dw']:.6g}, (mm_ok != 1 ? 0 : 1))",
        f"  parameters l_mm=agauss(l, {mm['dl']:.6g}, (mm_ok != 1 ? 0 : 1))",
        f"  parameters delvto_mm=agauss(0, {mm['delvto']:.6g}/{area}, (mm_ok != 1 ? 0 : 1))",
        f"  parameters factuo_mm=agauss(1, {mm['factuo']:.6g}/{area}, (mm_ok != 1 ? 0 : 1))",
        f"  parameters w_f=max(w/ng, wmin)",
        f"  parameters as_eff=(as <= 1e-50 ? w_f*(z1+((ng-1)/2)*z2) : as)",
        f"  parameters ad_eff=(ad <= 1e-50 ? w_f*(z1+((ng-1)/2)*z2) : ad)",
        f"  parameters ps_eff=(ps <= 1e-50 ? 2*(w_f*((ng-1)/2+1)+z1+(ng-1)/2*z2) : ps)",
        f"  parameters pd_eff=(pd <= 1e-50 ? 2*(w_f*((ng-1)/2+1)+z1+(ng-1)/2*z2) : pd)",
        f"  nsg13_lv_{device} (d g s b) {model} w=w_mm l=l_mm nf=ng mult=m as=as_eff ad=ad_eff ps=ps_eff pd=pd_eff dta=trise ngcon=2 delvto=delvto_mm factuo=factuo_mm $mfactor=$mfactor",
        "ends",
        "",
    ]


def _cmim_subckt(*, mismatch: bool) -> list[str]:
    if not mismatch:
        return [
            "subckt cap_cmim (plus minus)",
            "  parameters l=7u w=7u mm_ok=0 sf=1e-6 ic=1e10 $mfactor=1",
            "  r1 (plus c1) ihp_res r=55m $mfactor=$mfactor",
            f"  c1 (c1 minus) ihp_cap c={CMIM_C} $mfactor=$mfactor",
            "ends",
            "",
        ]
    return [
        "subckt cap_cmim (plus minus)",
        "  parameters l=7u w=7u mm_ok=1 sf=1e-6 ic=1e10 $mfactor=1",
        f"  parameters c_nom={CMIM_C}",
        "  parameters c_eff=agauss(c_nom, c_nom*0.01/sqrt(l*w*1e12), (mm_ok != 1 ? 0 : 1))",
        "  r1 (plus c1) ihp_res r=55m $mfactor=$mfactor",
        "  c1 (c1 minus) ihp_cap c=c_eff $mfactor=$mfactor",
        "ends",
        "",
    ]


def emit_corner(
    corner: str,
    section: str,
    models: dict[str, dict[str, str]],
    corner_text: str,
    *,
    mismatch: bool = False,
) -> Path:
    scales = corner_params(corner_text, section)
    env = dict(SAFE)
    env.update(scales)
    for device in ("nmos", "pmos"):
        mm = f"sg13g2_lv_{device}_vfbo_mm"
        plain = f"sg13g2_lv_{device}_vfbo"
        if mm in env and plain not in env:
            env[plain] = 1.0

    lines = [
        f"// VACASK corner `{corner}` - generated from upstream/xyce (Open-PDK)",
        f"// Scales: cornerMOSlv.lib `{section}` x sg13g2_moslv_parm.lib",
        "// Do not edit by hand; regenerate with scripts/gen_vacask_corners.py",
        "",
        'load "osdi/psp103.osdi"',
        'load "resistor.osdi"',
        'load "capacitor.osdi"',
        "",
        "model ihp_res resistor",
        "model ihp_cap capacitor",
        "",
    ]

    for mname in ("sg13g2_lv_nmos_psp", "sg13g2_lv_pmos_psp"):
        evaluated: list[tuple[str, float]] = []
        for key, raw in models[mname].items():
            if key.lower() in SKIP_PARAMS:
                continue
            try:
                val = eval_expr(raw, env) if needs_eval(raw) else float(raw)
            except Exception as exc:
                lines.append(f"// skip {mname}.{key}={raw!r} ({exc})")
                continue
            evaluated.append((key.lower(), val))
        lines.extend(_wrap_model_card(mname, evaluated))
        lines.append("")

    lines.extend(_mos_subckt("nmos", "sg13g2_lv_nmos_psp", mismatch=mismatch))
    lines.extend(_mos_subckt("pmos", "sg13g2_lv_pmos_psp", mismatch=mismatch))
    lines.extend(_cmim_subckt(mismatch=mismatch))

    out = ROOT / f"{corner}.sim"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} ({out.stat().st_size} bytes)")
    return out


def main() -> int:
    corner_text = (XYCE / "cornerMOSlv.lib").read_text(encoding="utf-8", errors="replace")
    parm_text = (XYCE / "sg13g2_moslv_parm.lib").read_text(encoding="utf-8", errors="replace")
    models = parse_models(parm_text)
    for corner, section in (("tt", "mos_tt"), ("ss", "mos_ss"), ("ff", "mos_ff")):
        emit_corner(corner, section, models, corner_text, mismatch=False)
    emit_corner("mc", "mos_tt", models, corner_text, mismatch=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
