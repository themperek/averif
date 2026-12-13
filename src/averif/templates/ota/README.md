# Level-1 5T OTA

A five-transistor OTA (NMOS differential pair `M1`/`M2`, PMOS active mirror load
`M3`/`M4`, NMOS tail `M5`, diode bias `M6`) using ngspice `level=1` model cards
written in this project. It is a teaching circuit — not a foundry PDK design —
and runs out of the box on stock `ngspice` (no `openvaf-r` or Spectre required).

## Checks in `spec.py`

| ID | Requirement | Measure |
| :--- | :--- | :--- |
| `S1` | Open-loop DC gain > 40 dB | `lib.dc_gain` |
| `S2` | Unity-gain bandwidth > 5 MHz | `lib.gain_bandwidth` |
| `PM1` | Unity-gain phase margin > 60 deg (Tian) | `lib.tian_phase_margin` |
| `OP1` | Minimum MOSFET `Vds - Vdsat` > 50 mV | `lib.min_saturation_margin` |
| `P1` | Quiescent supply current < 30 uA | `lib.quiescent_current` |

## First 5 minutes

```bash
# 1. Run the full check suite and inspect the scorecard + Bode plots
averif run
averif show
# Plots live under store/latest/assets/ (S1/S2 Bode, PM1 Tian loop gain)

# 2. Inspect every transistor's operating point (Id, Vov, Vds-Vdsat, gm/Id, region)
averif sim --analysis dcop --devices

# 3. Sweep bias current and inspect gain / GBW / power trade-offs
averif sweep --profile opt --vary ibias=5u:25u:5
averif show

# 4. Pin a baseline, try a new bias point, and compare scorecards
averif run --as baseline
averif run --set ibias=15u --as bias_15u
averif compare baseline bias_15u

# 5. Run the simulator-free unit test for your starter custom measure
pytest tests/
```

When you are ready for foundry PDK circuits, see `examples/ota_full_flow` and
`examples/ihp_ota_basic` in the `averif` repository.
