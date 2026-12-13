"""Analytic fake simulator for license-free end-to-end runs.

The waveforms are a stand-in for the bundled OTA and comparator examples.
They are not a simulation of the netlist. A project must opt in with
``[simulator.fake] model = "ota"`` or ``"comparator"``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from averif.errors import PlanError
from averif.measure import Wave
from averif.sim.base import Rendered, SimRequest, wants_save_all
from averif.sim.common import load_npz_waves, prepare_work_dir, save_npz_waves

FAKE_MODELS = frozenset({"ota", "comparator"})
SYNTHETIC_NOTE = "Analytic stand-in. Not a circuit result."
VERSION_TAG = "fake-1"


def require_model(model: str | None) -> None:
    """Refuse ``--sim fake`` unless this project opted into a bundled stand-in."""
    if model in FAKE_MODELS:
        return
    raise PlanError(
        "the fake engine does not simulate this netlist; "
        "it is an analytic stand-in for the bundled ota and comparator examples. Use ngspice."
    )


class FakeSimulator:
    """Simulator-protocol wrapper around the bundled analytic stand-in models."""

    name = "fake"
    version_tag = VERSION_TAG

    def __init__(self, *, model: str | None = None):
        self.model = model

    def version(self) -> str:
        return VERSION_TAG

    def preflight(self) -> None:
        require_model(self.model)

    def check_supported(self, request: SimRequest) -> None:
        require_model(self.model)

    def render(self, request: SimRequest) -> Rendered:
        self.check_supported(request)
        tokens = request.save
        if wants_save_all(tokens):
            tokens = tuple(sorted(request.resolved.keys())) or ("out",)
        payload = {
            "analysis": request.analysis,
            "corner": request.corner,
            "mc": request.mc,
            "mc_variations": request.mc_variations,
            "params": {key: float(request.params[key]) for key in sorted(request.params)},
            "save": list(tokens),
            "resolved": {key: str(request.resolved[key]) for key in sorted(request.resolved)},
        }
        return Rendered(
            text=json.dumps(payload, indent=2, sort_keys=True) + "\n",
            filename="fake_request.json",
            seed_files=[],
            search_paths=[],
        )

    def run(self, rendered: Rendered, work_dir: Path) -> dict[str, Any]:
        _deck, raw_dir = prepare_work_dir(rendered, work_dir)
        payload = json.loads(rendered.text)
        try:
            waves = simulate(
                payload["analysis"],
                payload["params"],
                payload["corner"],
                payload["mc"],
                tuple(payload["save"]),
                payload["resolved"],
            )
        except Exception as exc:
            return {
                "ok": False,
                "returncode": 1,
                "log": str(exc),
                "raw_dir": raw_dir,
            }
        save_npz_waves(raw_dir / "waves.npz", waves)
        return {
            "ok": True,
            "returncode": 0,
            "log": "fake simulator\n",
            "raw_dir": raw_dir,
        }

    def list_signals(self, raw_dir: Path) -> list[str]:
        waves = load_npz_waves(Path(raw_dir) / "waves.npz")
        return sorted(waves, key=str.lower)

    def dataset(
        self, raw_dir: Path, save: tuple[str, ...], resolved: dict[str, str]
    ) -> dict[str, Wave]:
        waves = load_npz_waves(Path(raw_dir) / "waves.npz")
        if wants_save_all(save):
            return waves
        out: dict[str, Wave] = {}
        for token in save:
            if token not in waves:
                raise KeyError(f"signal {token!r} missing in {raw_dir}")
            out[token] = waves[token]
        return out


_MC_OFFSETS = np.clip(np.random.default_rng(20261113).normal(0.0, 0.0032, size=4096), -0.015, 0.015)


def true_offset(corner: str, mc: int | None) -> float:
    """Input-referred offset used by the comparator waveforms."""
    if mc is not None:
        return float(_MC_OFFSETS[int(mc) - 1])
    return {"tt": 0.001, "ss": 0.002, "ff": -0.0004, "mc": 0.0}.get(corner, 0.0)


def dc_gain_db(params: dict[str, float], corner: str) -> float:
    temp = params.get("temperature", 27.0)
    cload = params.get("cload", 1e-12)
    gain = 46.0 - 0.03 * (temp - 27.0)
    if cload >= 2e-12:
        gain -= 2.5
    gain += {"ss": -1.0, "ff": 0.5, "tt": 0.0}.get(corner, 0.0)
    return gain


def phase_margin_deg(params: dict[str, float], corner: str) -> float:
    temp = params.get("temperature", 27.0)
    cload = params.get("cload", 1e-12)
    margin = 78.0
    margin += {"tt": 0.0, "ss": 2.0, "ff": -6.0}.get(corner, 0.0)
    if temp <= 0.0:
        margin -= 4.0
    elif temp >= 100.0:
        margin -= 1.5
    if cload >= 2e-12:
        margin -= 3.0
    return margin


def quiescent_current(params: dict[str, float]) -> float:
    temp = params.get("temperature", 27.0)
    ibias = params.get("ibias", 20e-6)
    return 2.0 * ibias * (1.0 + 0.001 * (temp - 27.0))


def prop_delay_seconds(corner: str, overdrive: float) -> float:
    overdrive = max(abs(overdrive), 1e-9)
    extra = 18e-12 * (0.010 / overdrive)
    corner_extra = {"tt": 0.0, "ss": 32e-12, "ff": -12e-12, "mc": 0.0}.get(corner, 0.0)
    return 62e-12 + extra + corner_extra


def recovery_seconds(corner: str) -> float:
    return 128e-12 + {"ss": 8e-12, "tt": 0.0, "ff": -10e-12, "mc": 0.0}.get(corner, 0.0)


def simulate(
    analysis: str,
    params: dict[str, float],
    corner: str,
    mc: int | None,
    save: tuple[str, ...],
    resolved: dict[str, str],
) -> dict[str, Wave]:
    """Return deterministic waveforms keyed by the requested save tokens."""
    if analysis == "ac":
        return _ac(params, corner, save, resolved)
    if analysis == "stb":
        return _stb(params, corner, save, resolved)
    if analysis == "dcop":
        return _dcop(params, save)
    if analysis in ("tran_strobe", "tran", "tran_recovery"):
        return _tran(analysis, params, corner, mc, save, resolved)
    raise RuntimeError(f"fake simulator has no waveform model for analysis {analysis!r}")


def _ac(params: dict[str, float], corner: str, save: tuple[str, ...], resolved: dict[str, str]) -> dict[str, Wave]:
    freq = np.logspace(0, 9, 200)
    freq[0] = 1.0
    magnitude = 10 ** (dc_gain_db(params, corner) / 20.0)
    waves: dict[str, Wave] = {}
    for token in save:
        net = resolved.get(token, token)
        if _is_output(token, net):
            scale = magnitude
        elif _is_negative_input(token, net):
            scale = 0.0
        else:
            scale = 1.0
        waves[token] = Wave(freq, np.full(freq.shape, scale))
    return waves


def _stb(params: dict[str, float], corner: str, save: tuple[str, ...], resolved: dict[str, str]) -> dict[str, Wave]:
    ugf = 50e6
    freq = np.unique(np.concatenate([np.logspace(0, 9, 400), [ugf]]))
    freq.sort()
    magnitude = ugf / freq
    margin = phase_margin_deg(params, corner)
    phase = (margin - 180.0) * (np.log10(freq) / np.log10(ugf))
    wave = Wave(freq, magnitude, phase=phase)
    return {token: wave for token in save}


def _dcop(params: dict[str, float], save: tuple[str, ...]) -> dict[str, Wave]:
    current = quiescent_current(params)
    wave = Wave(np.array([0.0]), np.array([-current]))
    return {token: wave for token in save}


def _tran(
    analysis: str,
    params: dict[str, float],
    corner: str,
    mc: int | None,
    save: tuple[str, ...],
    resolved: dict[str, str],
) -> dict[str, Wave]:
    vdd = float(params.get("vdd", 1.2))
    tstop = float(params.get("tstop", 1.5e-9))
    trise = float(params.get("trise", 20e-12))
    count = max(int(tstop / 2e-12) + 1, 400)
    time = np.linspace(0.0, tstop, count)
    offset = true_offset(corner, mc)
    if analysis == "tran_recovery":
        clock = _two_pulses(time, trise, vdd)
        delay = min(recovery_seconds(corner), 0.45e-9)
        diff = _rising(time, 1.5e-9 + delay, trise, vdd)
    else:
        clock = _rising(time, 0.5e-9, trise, vdd)
        vos = float(params.get("vos", 0.0))
        if vos >= offset:
            raw = prop_delay_seconds(corner, vos - offset)
            delay = min(raw, 0.45e-9)
            diff = _rising(time, 0.5e-9 + delay, trise, vdd)
        else:
            diff = np.zeros_like(time)
    outp = diff
    outn = np.zeros_like(time)
    waves: dict[str, Wave] = {}
    for token in save:
        kind = _signal_kind(token, resolved.get(token, token))
        if kind == "clock":
            waves[token] = Wave(time, clock)
        elif kind == "outn":
            waves[token] = Wave(time, outn)
        else:
            waves[token] = Wave(time, outp)
    return waves


def _rising(time: np.ndarray, t_cross: float, trise: float, vdd: float) -> np.ndarray:
    start = t_cross - trise / 2.0
    return np.clip((time - start) / trise, 0.0, 1.0) * vdd


def _two_pulses(time: np.ndarray, trise: float, vdd: float) -> np.ndarray:
    width = 0.4e-9

    def pulse(t_cross: float) -> np.ndarray:
        return _rising(time, t_cross, trise, vdd) - _rising(time, t_cross + width, trise, vdd)

    return np.clip(pulse(0.5e-9) + pulse(1.5e-9), 0.0, vdd)


def _is_output(token: str, net: str) -> bool:
    label = f"{token} {net}"
    return "output" in label or net in ("out", "outp", "outn")


def _is_negative_input(token: str, net: str) -> bool:
    """The bundled OTA bench drives the negative input with AC 0."""
    return "input_n" in f"{token} {net}" or net in ("inn", "in_n")


def _signal_kind(token: str, net: str) -> str:
    label = f"{token} {net}"
    if "clock" in label or net in ("clk", "clock"):
        return "clock"
    if "output_n" in label or net in ("outn", "out_n"):
        return "outn"
    if "output" in label or net in ("outp", "out"):
        return "outp"
    return "other"


def version() -> str:
    return VERSION_TAG
