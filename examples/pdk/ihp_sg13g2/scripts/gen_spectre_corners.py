#!/usr/bin/env python3
"""Generate Spectre corner decks ``tt.scs`` / ``ss.scs`` / ``ff.scs`` / ``mc.scs``.

Why not include ``upstream/xyce/cornerMOSlv.lib`` directly?
  That file (and ``sg13g2_moslv_parm.lib``) targets Xyce: ``YPSP103_VA``,
  lowercase model params, and expressions that reference instance variables
  (``w``, ``l``, ``ng``, ``pre_layout``, ternaries). Cadence Spectre ahdl
  ``PSP103VA`` needs uppercase params and numeric model cards.

This script evaluates Xyce parm × ``mos_tt|ss|ff`` scales (``pre_layout=1``,
``rfmode=0``) into Spectre-ready decks next to ``verilog-a/``.

Upstream (Apache-2.0):
  https://github.com/IHP-GmbH/IHP-Open-PDK/tree/main/ihp-sg13g2/libs.tech/xyce/models

Regenerate:
  ./venv/bin/python examples/pdk/ihp_sg13g2/scripts/gen_spectre_corners.py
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

# Relative 1σ from models/sg13g2_moslv_stat.lib (ngspice gauss variation).
# Spectre: mean=1 multipliers on tt-baked model params; std is absolute on that mean.
PROCESS_SIGMA: dict[str, float] = {
    "sg13g2_lv_nmos_vfbo": 0.0050,
    "sg13g2_lv_nmos_ctl": 0.1562,
    "sg13g2_lv_nmos_rsw1": 0.0407,
    "sg13g2_lv_nmos_muew": 0.0320,
    "sg13g2_lv_nmos_dphibo": 0.0656,
    "sg13g2_lv_nmos_dphibl": 0.1135,
    "sg13g2_lv_nmos_dphibw": 0.1197,
    "sg13g2_lv_nmos_dphiblw": 0.0135,
    "sg13g2_lv_nmos_themuo": 0.0026,
    "sg13g2_lv_nmos_thesatl": 0.0908,
    "sg13g2_lv_nmos_thesatw": 0.0272,
    "sg13g2_lv_nmos_thesatlw": 0.1503,
    "sg13g2_lv_nmos_toxo": 0.0133,
    "sg13g2_lv_nmos_toxovo": 0.0133,
    "sg13g2_lv_nmos_cjorbot": 0.0267,
    "sg13g2_lv_nmos_cjorsti": 0.0267,
    "sg13g2_lv_nmos_cjorgat": 0.0267,
    "sg13g2_lv_pmos_vfbo": 0.0050,
    "sg13g2_lv_pmos_ctl": 0.1880,
    "sg13g2_lv_pmos_rsw1": 0.0727,
    "sg13g2_lv_pmos_muew": 0.0235,
    "sg13g2_lv_pmos_dphibo": 0.1078,
    "sg13g2_lv_pmos_dphibl": 0.1412,
    "sg13g2_lv_pmos_dphibw": 1.4858,
    "sg13g2_lv_pmos_dphiblw": 1.0e-9,
    "sg13g2_lv_pmos_themuo": 0.0247,
    "sg13g2_lv_pmos_thesatl": 0.1718,
    "sg13g2_lv_pmos_thesatw": 0.0427,
    "sg13g2_lv_pmos_thesatlw": 0.1667,
    "sg13g2_lv_pmos_toxo": 0.0133,
    "sg13g2_lv_pmos_toxovo": 0.0133,
    "sg13g2_lv_pmos_cjorbot": 0.0267,
    "sg13g2_lv_pmos_cjorsti": 0.0267,
    "sg13g2_lv_pmos_cjorgat": 0.0267,
}

# Model card key → process scale parameter (per device).
PROCESS_PARAM_MAP = {
    "sg13g2_lv_nmos_psp": {
        "VFBO": "sg13g2_lv_nmos_vfbo",
        "CTL": "sg13g2_lv_nmos_ctl",
        "RSW1": "sg13g2_lv_nmos_rsw1",
        "MUEW": "sg13g2_lv_nmos_muew",
        "DPHIBO": "sg13g2_lv_nmos_dphibo",
        "DPHIBL": "sg13g2_lv_nmos_dphibl",
        "DPHIBW": "sg13g2_lv_nmos_dphibw",
        "DPHIBLW": "sg13g2_lv_nmos_dphiblw",
        "THEMUO": "sg13g2_lv_nmos_themuo",
        "THESATL": "sg13g2_lv_nmos_thesatl",
        "THESATW": "sg13g2_lv_nmos_thesatw",
        "THESATLW": "sg13g2_lv_nmos_thesatlw",
        "TOXO": "sg13g2_lv_nmos_toxo",
        "TOXOVO": "sg13g2_lv_nmos_toxovo",
        "CJORBOT": "sg13g2_lv_nmos_cjorbot",
        "CJORSTI": "sg13g2_lv_nmos_cjorsti",
        "CJORGAT": "sg13g2_lv_nmos_cjorgat",
    },
    "sg13g2_lv_pmos_psp": {
        "VFBO": "sg13g2_lv_pmos_vfbo",
        "CTL": "sg13g2_lv_pmos_ctl",
        "RSW1": "sg13g2_lv_pmos_rsw1",
        "MUEW": "sg13g2_lv_pmos_muew",
        "DPHIBO": "sg13g2_lv_pmos_dphibo",
        "DPHIBL": "sg13g2_lv_pmos_dphibl",
        "DPHIBW": "sg13g2_lv_pmos_dphibw",
        "DPHIBLW": "sg13g2_lv_pmos_dphiblw",
        "THEMUO": "sg13g2_lv_pmos_themuo",
        "THESATL": "sg13g2_lv_pmos_thesatl",
        "THESATW": "sg13g2_lv_pmos_thesatw",
        "THESATLW": "sg13g2_lv_pmos_thesatlw",
        "TOXO": "sg13g2_lv_pmos_toxo",
        "TOXOVO": "sg13g2_lv_pmos_toxovo",
        "CJORBOT": "sg13g2_lv_pmos_cjorbot",
        "CJORSTI": "sg13g2_lv_pmos_cjorsti",
        "CJORGAT": "sg13g2_lv_pmos_cjorgat",
    },
}

# Local mismatch from sg13g2_moslv_mismatch.lib (same numbers as ngspice
# mos_tt_mismatch). Spectre AHDL PSP103VA has no instance delvto/factuo, so:
#   mm_vth_*  Pelgrom A_vt (V·µm) → series gate V = A/sqrt(m*w*l*1e12)
#   mm_uo_*   Pelgrom A_μ (1·µm)  → W *= (1 + A/sqrt(...))  ≈ factuo
#   mm_dw/dl  absolute σ (m)      → W += dw, L += dl
MISMATCH_LOCAL = {
    "nmos": {
        "vth": ("mm_vth_n", 0.0039),
        "uo": ("mm_uo_n", 0.005),
        "dw": ("mm_dw_n", 4e-9),
        "dl": ("mm_dl_n", 2e-9),
    },
    "pmos": {
        "vth": ("mm_vth_p", 0.0022),
        "uo": ("mm_uo_p", 0.0033),
        "dw": ("mm_dw_p", 4e-9),
        "dl": ("mm_dl_p", 2e-9),
    },
}

# MIM capacitor (models/capacitors_cmim*.lib): area + perimeter, 1 %/sqrt(um^2) mismatch.
CMIM_AREA = 1.5e-15  # F/um^2
CMIM_PERIM = 40e-18  # F/um
CMIM_MISMATCH = ("mm_cmim", 0.01)
CMIM_C = "({area:g}*(l/sf)*(w/sf) + {perim:g}*2*((l/sf)+(w/sf)))".format(area=CMIM_AREA, perim=CMIM_PERIM)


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


def emit_corner(corner: str, section: str, models: dict[str, dict[str, str]], corner_text: str) -> Path:
    scales = corner_params(corner_text, section)
    env = dict(SAFE)
    env.update(scales)
    for device in ("nmos", "pmos"):
        mm = f"sg13g2_lv_{device}_vfbo_mm"
        plain = f"sg13g2_lv_{device}_vfbo"
        if mm in env and plain not in env:
            env[plain] = 1.0

    lines = [
        f"// Spectre corner `{corner}` — generated from upstream/xyce (Open-PDK)",
        f"// Scales: cornerMOSlv.lib `{section}` × sg13g2_moslv_parm.lib",
        "// Do not edit by hand; regenerate with scripts/gen_spectre_corners.py",
        "simulator lang=spectre",
        "",
        'ahdl_include "verilog-a/psp103/psp103.va"',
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
            evaluated.append((key.upper(), val))

        lines.extend(_wrap_model_card(mname, evaluated, scale_map=None))
        lines.append("")

    lines += _nominal_subckts()
    out = ROOT / f"{corner}.scs"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} ({out.stat().st_size} bytes)")
    return out


def _wrap_model_card(
    mname: str,
    evaluated: list[tuple[str, float]],
    scale_map: dict[str, str] | None,
) -> list[str]:
    parts = [f"model {mname} PSP103VA"]
    for k, v in evaluated:
        if k == "TYPE":
            parts.append(f"TYPE={int(v)}")
            continue
        if scale_map and k in scale_map:
            parts.append(f"{k}={v:.8g}*{scale_map[k]}")
        else:
            parts.append(f"{k}={v:.8g}")
    lines: list[str] = []
    chunk = parts[0]
    for p in parts[1:]:
        if len(chunk) + len(p) + 1 > 100:
            lines.append(chunk + " \\")
            chunk = "    " + p
        else:
            chunk += " " + p
    lines.append(chunk)
    return lines


def _nominal_subckts() -> list[str]:
    # mm_ok is accepted for netlist compatibility with the mismatch corner.
    return [
        "subckt sg13_lv_nmos (d g s b)",
        "parameters w=1e-6 l=0.13e-6 ng=1 mm_ok=1",
        "N1 (d g s b) sg13g2_lv_nmos_psp W=w L=l NF=ng",
        "ends sg13_lv_nmos",
        "",
        "subckt sg13_lv_pmos (d g s b)",
        "parameters w=1e-6 l=0.13e-6 ng=1 mm_ok=1",
        "P1 (d g s b) sg13g2_lv_pmos_psp W=w L=l NF=ng",
        "ends sg13_lv_pmos",
        "",
        *_cmim_subckt(mismatch=False),
    ]


def _cmim_subckt(mismatch: bool) -> list[str]:
    """MIM capacitor ``cap_cmim`` (typical CJ/CJSW; temperature coefficients dropped)."""
    name, _std = CMIM_MISMATCH
    params = "parameters l=7u w=7u mm_ok=0 sf=1e-6 ic=1e10"
    cap = CMIM_C
    if mismatch:
        params += f" {name}=0"
        cap = f"{CMIM_C}*(1+{name}*mm_ok/sqrt(l*w*1e12))"
    return [
        "subckt cap_cmim (PLUS MINUS)",
        params,
        "R1 (PLUS c1) resistor r=55m",
        f"C1 (c1 MINUS) capacitor c={cap}",
        "ends cap_cmim",
        "",
    ]


def _mc_device_subckt(device: str, model: str, fet: str) -> list[str]:
    """One LV MOS subckt with ngspice-equivalent local mismatch."""
    mm = MISMATCH_LOCAL[device]
    vth, _ = mm["vth"]
    uo, _ = mm["uo"]
    dw, _ = mm["dw"]
    dl, _ = mm["dl"]
    area = "sqrt(m*w*l*1e12)"
    params = (
        f"parameters w=1e-6 l=0.13e-6 ng=1 m=1 mm_ok=1 "
        f"{vth}=0 {uo}=0 {dw}=0 {dl}=0"
    )
    # factuo ≈ (1 + A_μ/√(WL)); geometric W/L like ngspice agauss(w, dw_mm).
    # mm_ok=0 switches local mismatch off per instance (shared periphery devices).
    weff = f"(w+{dw}*mm_ok)*(1+{uo}*mm_ok/{area})"
    leff = f"(l+{dl}*mm_ok)"
    return [
        f"subckt sg13_lv_{device} (d g s b)",
        params,
        f"Vmm (g gi) vsource dc={vth}*mm_ok/{area}",
        f"{fet} (d gi s b) {model} W={weff} L={leff} NF=ng",
        f"ends sg13_lv_{device}",
        "",
    ]


def _mc_subckts() -> list[str]:
    """Subckts with per-instance local mismatch (Vth + μ + W/L)."""
    return (
        _mc_device_subckt("nmos", "sg13g2_lv_nmos_psp", "N1")
        + _mc_device_subckt("pmos", "sg13g2_lv_pmos_psp", "P1")
        + _cmim_subckt(mismatch=True)
    )


def _mismatch_param_decls() -> list[str]:
    lines: list[str] = []
    for device in ("nmos", "pmos"):
        for key in ("vth", "uo", "dw", "dl"):
            pname, _std = MISMATCH_LOCAL[device][key]
            lines.append(f"parameters {pname}=0")
    lines.append(f"parameters {CMIM_MISMATCH[0]}=0")
    return lines


def _mismatch_vary_lines() -> list[str]:
    lines: list[str] = []
    for device in ("nmos", "pmos"):
        for key in ("vth", "uo", "dw", "dl"):
            pname, std = MISMATCH_LOCAL[device][key]
            lines.append(f"        vary {pname} dist=gauss std={std:.6g}")
    name, std = CMIM_MISMATCH
    lines.append(f"        vary {name} dist=gauss std={std:.6g}")
    return lines


def emit_mc(models: dict[str, dict[str, str]], corner_text: str) -> Path:
    """Spectre MC corner: tt-baked models × process scales + local mismatch.

    Process σ from ``models/sg13g2_moslv_stat.lib``. Local mismatch mirrors
    ngspice ``mos_tt_mismatch`` (delvto / factuo / dw / dl) via series-gate Vth
    and W/L instance expressions (AHDL has no delvto/factuo instance params).
    """
    scales = corner_params(corner_text, "mos_tt")
    env = dict(SAFE)
    env.update(scales)
    for device in ("nmos", "pmos"):
        mm = f"sg13g2_lv_{device}_vfbo_mm"
        plain = f"sg13g2_lv_{device}_vfbo"
        if mm in env and plain not in env:
            env[plain] = 1.0

    lines = [
        "// Spectre corner `mc` — generated from upstream/xyce (Open-PDK)",
        "// tt × moslv_stat + local mismatch (delvto/factuo/dw/dl ≡ ngspice)",
        "// Do not edit by hand; regenerate with scripts/gen_spectre_corners.py",
        "simulator lang=spectre",
        "",
        'ahdl_include "verilog-a/psp103/psp103.va"',
        "",
        "// Process scale multipliers (mean 1 = tt); varied in statistics process {}",
    ]
    for name in sorted(PROCESS_SIGMA):
        lines.append(f"parameters {name}=1")
    lines.extend(_mismatch_param_decls())
    lines.append("")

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
            evaluated.append((key.upper(), val))
        lines.extend(_wrap_model_card(mname, evaluated, scale_map=PROCESS_PARAM_MAP[mname]))
        lines.append("")

    lines += _mc_subckts()
    lines += [
        "// Local mismatch ≡ ngspice mos_tt_mismatch; adapter uses variations=mismatch.",
        "statistics {",
        "    process {",
    ]
    for name, std in sorted(PROCESS_SIGMA.items()):
        lines.append(f"        vary {name} dist=gauss std={std:.6g}")
    lines += [
        "    }",
        "    mismatch {",
    ]
    lines += _mismatch_vary_lines()
    lines += [
        "    }",
        "}",
        "",
    ]
    out = ROOT / "mc.scs"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} ({out.stat().st_size} bytes)")
    return out


def main() -> int:
    corner_text = (XYCE / "cornerMOSlv.lib").read_text(encoding="utf-8", errors="replace")
    parm_text = (XYCE / "sg13g2_moslv_parm.lib").read_text(encoding="utf-8", errors="replace")
    models = parse_models(parm_text)
    for corner, section in (("tt", "mos_tt"), ("ss", "mos_ss"), ("ff", "mos_ff")):
        emit_corner(corner, section, models, corner_text)
    emit_mc(models, corner_text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
