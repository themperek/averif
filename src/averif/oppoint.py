"""Unified transistor operating-point representation across simulators.

Simulator-specific extraction lives in ``averif.sim.<engine>``; this module
provides the simulator-neutral ``DeviceOp`` and ``OpPoint`` data structures,
derived analog figures of merit (``vov``, ``vds_margin``, ``gm_id``, ``ro``,
``region``), and terminal table formatting for ``averif sim --devices``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterator, Sequence

from averif.units import format_display

_NAT_RE = re.compile(r"(\d+)")


def _natural_key(text: str) -> tuple[Any, ...]:
    return tuple(int(part) if part.isdigit() else part.lower() for part in _NAT_RE.split(text))

_MOS_TYPES = frozenset({"nmos", "pmos", "mos"})

_SPECTRE_REGIONS = {
    0: "CUTOFF",
    1: "TRIODE",
    2: "SAT",
    3: "SUBTH",
    4: "BREAKDOWN",
}


@dataclass(frozen=True)
class DeviceOp:
    """Operating point of one active device (typically a MOSFET).

    Voltages ``vgs``, ``vds``, ``vth``, ``vdsat`` and drain current ``id`` are
    normalized to positive magnitudes for both NMOS and PMOS so checks such as
    ``dev.vds_margin > 0.05`` work identically across polarities and models.
    """

    name: str
    raw_name: str
    model: str
    device_type: str
    id: float
    vgs: float
    vds: float
    vbs: float
    vth: float
    vdsat: float
    gm: float
    gds: float
    gmb: float = 0.0
    vov_override: float | None = None
    region_code: int | None = None
    raw: dict[str, float] = field(default_factory=dict)

    @property
    def is_mos(self) -> bool:
        return self.device_type in _MOS_TYPES

    @property
    def vov(self) -> float:
        """Gate overdrive voltage $V_{ov} = |V_{gs}| - |V_{th}|$ (V)."""
        if self.vov_override is not None:
            return float(self.vov_override)
        return float(self.vgs - self.vth)

    @property
    def vds_margin(self) -> float:
        """Saturation headroom $V_{ds} - V_{dsat}$ (V). Positive in saturation."""
        return float(self.vds - self.vdsat)

    @property
    def gm_id(self) -> float:
        """Transconductance efficiency $g_m / I_d$ ($\\mathrm{V}^{-1}$)."""
        if abs(self.id) <= 1e-18:
            return 0.0
        return float(self.gm / abs(self.id))

    @property
    def ro(self) -> float:
        """Small-signal output resistance $r_o = 1 / g_{ds}$ ($\\Omega$)."""
        if abs(self.gds) <= 1e-18:
            return float("inf")
        return float(1.0 / abs(self.gds))

    @property
    def intrinsic_gain(self) -> float:
        """Self-gain $g_m / g_{ds}$ (V/V)."""
        if abs(self.gds) <= 1e-18:
            return float("inf")
        return float(self.gm / abs(self.gds))

    @property
    def region(self) -> str:
        """Operating region: ``SAT``, ``TRIODE``, ``SUBTH``, ``CUTOFF``, or ``BREAKDOWN``."""
        if self.region_code is not None and int(self.region_code) in _SPECTRE_REGIONS:
            return _SPECTRE_REGIONS[int(self.region_code)]
        if abs(self.id) < 1e-15:
            return "CUTOFF"
        if self.vds < self.vdsat:
            return "TRIODE"
        if self.vov < 0.0:
            return "SUBTH"
        return "SAT"

    @property
    def is_saturated(self) -> bool:
        """True when the device operates in strong- or weak-inversion saturation."""
        return self.region in ("SAT", "SUBTH") and self.vds_margin >= 0.0


class OpPoint:
    """Collection of device operating points from one DC operating-point run."""

    def __init__(self, devices: dict[str, DeviceOp] | Sequence[DeviceOp]):
        if isinstance(devices, dict):
            items = list(devices.items())
        else:
            items = [(dev.name, dev) for dev in devices]
        items.sort(key=lambda pair: _natural_key(pair[0]))
        self._devices = dict(items)

    @property
    def devices(self) -> dict[str, DeviceOp]:
        return dict(self._devices)

    def names(self) -> list[str]:
        return list(self._devices.keys())

    def mos(self) -> list[DeviceOp]:
        return [dev for dev in self._devices.values() if dev.is_mos]

    def __len__(self) -> int:
        return len(self._devices)

    def __iter__(self) -> Iterator[str]:
        return iter(self._devices)

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        try:
            self.device(key)
            return True
        except KeyError:
            return False

    def __getitem__(self, key: str) -> DeviceOp:
        return self.device(key)

    def device(self, name: str) -> DeviceOp:
        """Resolve a device by exact name, raw name, or unambiguous leaf name.

        Examples: ``op["M5"]``, ``op["xdut.m5"]``, ``op["XM5"]``.
        """
        query = name.strip()
        if not query:
            raise KeyError("empty device name")
        q_low = query.lower()

        # 1. Exact canonical or raw name match (case-insensitive).
        for dev in self._devices.values():
            if dev.name.lower() == q_low or dev.raw_name.lower() == q_low:
                return dev

        # 2. Trailing dot-separated path match (e.g. "m5" matches "xdut.m5").
        suffix = f".{q_low}"
        matches = [
            dev
            for dev in self._devices.values()
            if dev.name.lower().endswith(suffix) or dev.raw_name.lower().endswith(suffix)
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = ", ".join(dev.name for dev in matches)
            raise KeyError(f"ambiguous device name {name!r}; matches: {names}")

        # 3. Allow "M5" to match PDK subcircuit wrapper "xdut.xm5" when unambiguous.
        if not q_low.startswith("x"):
            x_suffix = f".x{q_low}"
            x_matches = [
                dev
                for dev in self._devices.values()
                if dev.name.lower() == f"x{q_low}" or dev.name.lower().endswith(x_suffix)
            ]
            if len(x_matches) == 1:
                return x_matches[0]
            if len(x_matches) > 1:
                names = ", ".join(dev.name for dev in x_matches)
                raise KeyError(f"ambiguous device name {name!r}; matches: {names}")

        known = ", ".join(self._devices) or "(none)"
        raise KeyError(f"unknown device {name!r}; available: {known}")

    def min_vds_margin(self, devices: Sequence[str] | None = None) -> tuple[str, float]:
        """Return ``(device_name, min_vds_margin)`` over all MOS devices or a named subset."""
        selected = [self.device(name) for name in devices] if devices else self.mos()
        if not selected:
            raise KeyError("no MOS devices in operating point")
        worst = min(selected, key=lambda dev: dev.vds_margin)
        return worst.name, worst.vds_margin


def canonical_device_name(raw_name: str) -> str:
    """Normalize simulator instance paths like ``m.xdut.m4`` or ``n.xdut.xm4.nsg13_lv_p``."""
    text = raw_name.strip()
    parts = [part for part in text.split(".") if part]
    if not parts:
        return text
    # ngspice prefixes subcircuit-expanded primitives with their device letter (m., n., q., d.).
    if len(parts) >= 2 and len(parts[0]) == 1 and parts[0].lower() in {"m", "n", "q", "d"}:
        parts = parts[1:]
    # OSDI/PDK/mismatch MOS subcircuit wrappers often append a primitive leaf
    # (e.g. xdut.xm4.nsg13_lv_p, Xota.XM1.N1, Xota.XM1.M1).
    if len(parts) >= 2 and parts[-2].lower().startswith("xm"):
        leaf = parts[-1].lower()
        if leaf in {"m1", "m0", "n1", "n0", "p1", "p0"} or any(
            tag in leaf for tag in ("mos", "psp", "bsim", "sg13", "lv_n", "lv_p", "hv_n", "hv_p", "fet")
        ):
            parts = parts[:-1]
    return ".".join(parts)


def _model_leaf(model: str) -> str:
    leaf = model.strip().split(".")[-1].lower()
    if leaf.endswith("_main"):
        leaf = leaf[: -len("_main")]
    return leaf


def infer_mos_type(model: str, raw_name: str, params: dict[str, float], hint: str = "") -> str:
    """Classify a MOS device as ``nmos``, ``pmos``, or ``mos``."""
    # PSP uses ctype = -1 (PMOS) / +1 (NMOS). Spectre BSIM often writes
    # ctype = 2**31-1 when the field is unset; that must not force NMOS.
    ctype = params.get("ctype")
    if ctype is not None and abs(abs(ctype) - 1.0) < 1e-3:
        return "pmos" if ctype < 0 else "nmos"
    # Note: Spectre mos1 uses enum type=0 (NMOS) / type=1 (PMOS), whereas
    # PSP/BSIM use signed type=-1 (PMOS) / +1 (NMOS). Only negative `type` is
    # unambiguous; positive `type` is resolved via model/hint/vth below.
    mtype = params.get("type")
    if mtype is not None and mtype < 0:
        return "pmos"
    combined = f"{model} {raw_name} {hint}".lower()
    if any(tok in combined for tok in ("pmos", "pch", "pfet", "lv_p", "hv_p", "_pm", "p_1p")):
        return "pmos"
    if any(tok in combined for tok in ("nmos", "nch", "nfet", "lv_n", "hv_n", "_nm", "n_1p")):
        return "nmos"
    # Wrapped foundry cards are named p_<node>_… / n_<node>_…, not "pmos"/"nmos".
    leaf = _model_leaf(model)
    if leaf.startswith("p_"):
        return "pmos"
    if leaf.startswith("n_"):
        return "nmos"
    vth = params.get("vth", params.get("von"))
    if vth is not None:
        if vth < 0:
            return "pmos"
        if vth > 0:
            return "nmos"
    return "mos"


def normalize_mos_op(
    raw_name: str,
    model: str,
    params: dict[str, float],
    *,
    hint: str = "",
) -> DeviceOp | None:
    """Build a ``DeviceOp`` from raw simulator OP parameters, or ``None`` if not a MOSFET."""
    lower = {k.lower(): float(v) for k, v in params.items() if isinstance(v, (int, float)) and not math.isnan(float(v))}
    # Must look like a transistor operating point (has gm/gds or vgs/vds/id).
    has_transistor_keys = any(k in lower for k in ("gm", "vgs", "vdsat", "vdss", "vth", "von"))
    if not has_transistor_keys:
        return None

    dev_type = infer_mos_type(model, raw_name, lower, hint=hint)
    id_val = abs(_pick(lower, ("ids", "id", "i_d", "idrain"), 0.0))
    vgs_val = abs(_pick(lower, ("vgs", "vgsi"), 0.0))
    vds_val = abs(_pick(lower, ("vds", "vdsi"), 0.0))
    vbs_val = _pick(lower, ("vbs", "vbsi"), 0.0)
    vth_val = abs(_pick(lower, ("vth", "von", "vtho", "vto"), 0.0))
    vdsat_val = abs(_pick(lower, ("vdsat", "vdss", "vdsati"), 0.0))
    gm_val = abs(_pick(lower, ("gm",), 0.0))
    gds_val = abs(_pick(lower, ("gds",), 0.0))
    gmb_val = abs(_pick(lower, ("gmb", "gmbs"), 0.0))

    vov_override: float | None = None
    if "vgt" in lower:
        vov_override = float(lower["vgt"])
    elif "vgs_vth" in lower:
        vov_override = float(lower["vgs_vth"])

    region_code: int | None = None
    if "region" in lower:
        region_code = int(round(lower["region"]))

    return DeviceOp(
        name=canonical_device_name(raw_name),
        raw_name=raw_name,
        model=model,
        device_type=dev_type,
        id=id_val,
        vgs=vgs_val,
        vds=vds_val,
        vbs=vbs_val,
        vth=vth_val,
        vdsat=vdsat_val,
        gm=gm_val,
        gds=gds_val,
        gmb=gmb_val,
        vov_override=vov_override,
        region_code=region_code,
        raw=lower,
    )


def oppoint_from_dict(data: dict[str, dict[str, Any]]) -> OpPoint:
    """Construct an ``OpPoint`` from a user/test dict (used by ``SyntheticContext``)."""
    devices: dict[str, DeviceOp] = {}
    for name, raw in data.items():
        if isinstance(raw, DeviceOp):
            devices[raw.name] = raw
            continue
        model = str(raw.get("model", "mos"))
        dev_type = str(raw.get("device_type", raw.get("type", "")))
        numeric = {
            str(k): float(v)
            for k, v in raw.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        }
        dev = normalize_mos_op(name, model, numeric, hint=dev_type)
        if dev is None:
            dev = DeviceOp(
                name=name,
                raw_name=name,
                model=model,
                device_type=dev_type or "mos",
                id=abs(float(numeric.get("id", 0.0))),
                vgs=abs(float(numeric.get("vgs", 0.0))),
                vds=abs(float(numeric.get("vds", 0.0))),
                vbs=float(numeric.get("vbs", 0.0)),
                vth=abs(float(numeric.get("vth", 0.0))),
                vdsat=abs(float(numeric.get("vdsat", 0.0))),
                gm=abs(float(numeric.get("gm", 0.0))),
                gds=abs(float(numeric.get("gds", 0.0))),
                gmb=abs(float(numeric.get("gmb", 0.0))),
                raw=numeric,
            )
        devices[dev.name] = dev
    return OpPoint(devices)


def format_device_table(op: OpPoint) -> str:
    """Format a compact, readable terminal table of MOS operating points."""
    mos = op.mos()
    if not mos:
        return "(no MOS operating-point devices)"
    header = (
        "device",
        "type",
        "Id",
        "Vgs",
        "Vth",
        "Vov",
        "Vds",
        "Vdsat",
        "Vds-Vdsat",
        "gm",
        "ro",
        "gm/Id",
        "region",
    )
    rows: list[tuple[str, ...]] = []
    for dev in mos:
        ro_text = "inf" if math.isinf(dev.ro) else format_display(dev.ro, "Ohm")
        gmid_text = f"{dev.gm_id:.1f}" if dev.gm_id > 0 else "0.0"
        rows.append(
            (
                dev.name,
                dev.device_type,
                format_display(dev.id, "A"),
                format_display(dev.vgs, "V"),
                format_display(dev.vth, "V"),
                format_display(dev.vov, "V"),
                format_display(dev.vds, "V"),
                format_display(dev.vdsat, "V"),
                format_display(dev.vds_margin, "V"),
                format_display(dev.gm, "S"),
                ro_text,
                gmid_text,
                dev.region,
            )
        )
    widths = [max(len(header[i]), *(len(row[i]) for row in rows)) for i in range(len(header))]

    def _fmt(cells: tuple[str, ...]) -> str:
        parts = []
        for idx, cell in enumerate(cells):
            if idx in (0, 1, len(cells) - 1):
                parts.append(cell.ljust(widths[idx]))
            else:
                parts.append(cell.rjust(widths[idx]))
        return "  ".join(parts)

    return "\n".join([_fmt(header), *(_fmt(row) for row in rows)])


def _pick(mapping: dict[str, float], keys: tuple[str, ...], default: float) -> float:
    for key in keys:
        if key in mapping:
            return float(mapping[key])
    return default
