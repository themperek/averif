# Writing a measure

A measure is one linear function that returns one number. The spec names it.
The same function is what an AI draft and a hand-written spec both call, so
the definition of "bandwidth" does not change from project to project.

Use `averif.lib` when it already has the quantity. Write `measures.py` when
it does not.

## A measure

```python
import math

from averif import Context, invalid, measure

@measure(unit="Hz")
def bandwidth_3db(ctx: Context) -> float:
    r"""Half-power frequency $f_{-3\,\mathrm{dB}}$ where $|H(f)| = |H(10\,\mathrm{Hz})|/\sqrt{2}$."""
    run = ctx.sim("ac", save=["role:output"])
    gain_db = run.wave("role:output").db20()
    half_power = gain_db.value_at(f=10) - 20 * math.log10(math.sqrt(2))
    f3 = gain_db.crossing(half_power, edge="falling")
    if f3 is None:
        return invalid("gain never drops 3 dB inside the sweep")
    run.mark_vline(f3, label=f"f-3dB = {f3:.0f} Hz")
    return f3
```

The docstring states the equation. `run.mark_vline` / `mark_hline` /
`mark_span` record what was measured so a plot can show it. `invalid(...)`
is an honest non-number: the check becomes `not_evaluated`, not a pass.

`averif plan` calls the measure before any simulation, with a symbolic
waveform instead of samples. `wave.y[-1]`, `wave.phase`, `value_at`,
`crossing`, `min`, and `max` all return a symbolic number on that pass.
Do not treat `wave.y` as a NumPy array there. A `SyntheticContext` test is
where real samples are checked.

`ctx.sim` names an analysis from `design.toml` and the roles to keep.
`ctx.bisect` searches a parameter. `ctx.need` reads another measure's value.
The function does not invent a testbench. PSRR, for example, runs the signal
analysis and the supply analysis the design already declares.

## Test it without a simulator

```python
from averif.testing import SyntheticContext
from measures import bandwidth_3db

def test_bandwidth_3db():
    freq = ...  # a known single pole
    ctx = SyntheticContext(waves={"role:output": (freq, magnitude)})
    assert abs(bandwidth_3db(ctx) - 1.0e3) / 1.0e3 < 0.02
```

`waves` may be a callable `(analysis, params) -> {role: (x, y)}` when the
measure bisects and the waveform depends on the trial. For measures that read
transistor operating points via `run.oppoint()`, pass `oppoint={...}` (or a
callable `(analysis, params) -> OpPoint | dict`) to `SyntheticContext`.

## `averif.lib`

Each function has the equation in its docstring and a `SyntheticContext` test
in `tests/test_lib_measures.py`.

| Function | Equation | Unit |
| :--- | :--- | :--- |
| `dc_gain(ctx, out, in_p, in_n=None)` | \(A_0 = 20\log_{10}\|V_{out}/(V_{in,p}-V_{in,n})\|\) at 1 Hz. The inputs subtract as phasors, so a ±0.5 V differential drive is 1 V | dB |
| `phase_margin(ctx, probe)` | \(\mathrm{PM} = 180^\circ + \angle L(f_t)\) (Spectre `stb`/`iprobe`) | deg |
| `tian_phase_margin(ctx, voltage, current, analysis="ac_stb", v_param="ac_v", i_param="ac_i")` | \(\mathrm{PM} = 180^\circ + \angle T(f_t)\) via Tian dual injection (portable ngspice + Spectre) | deg |
| `min_saturation_margin(ctx, devices=None, analysis="dcop")` | \(\min_i (V_{ds,i} - V_{dsat,i})\) from `run.oppoint()` across MOSFETs | V |
| `quiescent_current(ctx, supply)` | \(I_Q\) from the DC operating point | A |
| `bandwidth_3db(ctx, out, analysis="ac", f_ref=10)` | half-power frequency, \(\|H\| = \|H(f_{ref})\|/\sqrt{2}\) (3.01 dB down); a single pole returns \(1/(2\pi RC)\) | Hz |
| `gain_bandwidth(ctx, out, in_p=None, in_n=None, analysis="ac")` | \(f_t\) where \(\|V_{out}/(V_{in,p}-V_{in,n})\|\) crosses 0 dB. Without `in_p` the gain is \(\|V_{out}\|\), which assumes a 1 V AC source | Hz |
| `slew_rate(ctx, out, analysis="tran")` | \(0.8\,\Delta V / (t_{90\%} - t_{10\%})\) on the first large edge. Limits may be written `gt("10 V/us")` | V/s |
| `settling_time(ctx, out, analysis="tran", tol=0.01, t_step=0)` | time after `t_step` until the wave stays inside `tol` of its final value. `invalid` when the last 5 % of the run is not inside the band | s |
| `psrr(ctx, out, supply, signal="ac", supply_analysis="ac_psrr", f=1)` | \(20\log_{10}\|A_v/A_{dd}\|\) at `f` | dB |
| `cmrr(ctx, out, diff_analysis="ac", cm_analysis="ac_cm", f=1)` | \(20\log_{10}\|A_{dm}/A_{cm}\|\) at `f` | dB |
| `integrated_noise(ctx, spectrum="onoise_spectrum", analysis="noise")` | \(\sqrt{\int S(f)^2\,df}\) with \(S\) in V/√Hz | V |
| `delay(ctx, start, stop, analysis="tran", level=0.5, edge_start="auto", edge_stop="auto")` | difference of the crossings at `level` of each wave's own swing. `auto` takes the direction of the first crossing | s |
| `offset_bisection(ctx, analysis, param, observe, lo, hi, tol, level)` | voltage parameter at which `observe` ends at `level`. For a current or a code, write a measure with `ctx.bisect` | V |

AC crossings on a geometric frequency grid (`.ac dec`) interpolate in
\(\log f\). Linear grids and transients interpolate linearly.

`lib.bandwidth_3db` is what `averif init hello` checks. The comparator example
keeps its own `input_offset` and `prop_delay` because those depend on
`ctx.need` and Monte Carlo figures.
