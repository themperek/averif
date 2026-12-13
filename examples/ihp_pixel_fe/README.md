# ihp_pixel_fe: Timepix3-style hybrid pixel front-end (IHP SG13G2)

One analog pixel of a large hybrid pixel matrix: charge-sensitive amplifier
(CSA) with Krummenacher feedback, a continuous discriminator with a 5-bit
threshold trim DAC, and a digital polarity bit. Every pixel device is a PDK
device (`sg13_lv_nmos`, `sg13_lv_pmos`, `cap_cmim`); only the column
periphery (DACs) is ideal in the testbench.

## Requirements and how they are checked

Energies are silicon-sensor deposits, 3.65 eV per electron-hole pair
(1 keV = 274 e⁻).

| Requirement | Checks | Note |
| :--- | :--- | :--- |
| Both polarities, digital switch only | every check runs `polarity=e,h` | `pol` bit + per-polarity DAC codes (`vfbk_e/h`, `vthr`) |
| Dynamic range to 40 keV | A1, L1 (< 10 % gain deviation), H3, T1, T2 | ToT monotonic 4 to 40 keV |
| Minimum threshold 3 keV | H1 (10 keV fires), H2 (2 keV does not) | global threshold calibrated per energy |
| ENC < 500 eV | N1 (C_det 50 and 100 fF), N2 (PVT) | CSA output noise, 1 kHz to 10 GHz |
| Trimmed threshold spread < 300 eV at 3 and 30 keV | R1 to R4 (Monte Carlo, 50 pixels) | U1 to U4 untrimmed, C1 to C4 trim range |
| Power | P1, P2 < 8 µA | Timepix4 analog budget ~7.5 µA |
| Temperature | P2, N2, H4, H5 at −20, 27, 60 °C × tt/ss/ff | threshold recalibrated per corner |
| Manufacturable | `dut/dut.cir` | PDK devices only, biases from column DACs |

`spec.py` tags: `smoke` (P1, H1), `opt` (nominal performance), `mc`
(equalization), `signoff` (PVT). `--profile signoff` runs everything.

## Literature baseline

| | Timepix3 | Timepix4 | This example |
| :--- | :--- | :--- | :--- |
| CSA | Krummenacher, Cf ≈ 3 fF | Krummenacher | Krummenacher, Cf = 1.6 × 1.6 µm MIM ≈ 4.1 fF |
| ENC | ≈ 60 e⁻ | | 88 e⁻ (322 eV) at 50 fF, 111 e⁻ (406 eV) at 100 fF |
| Trimmed spread | ≈ 30 e⁻ | | 9 to 16 e⁻ (33 to 57 eV), simulated mismatch only |
| Trim DAC | 4 bit | 5 bit | 5 bit |
| Analog current | | ≈ 7.5 µA | ≈ 4.2 µA |

Sources: De Gaspari et al., JINST 9 C01037 (2014), the Timepix3 analog front
end; Poikela et al., JINST 9 C05013 (2014), Timepix3; Llopart et al., JINST 17
C01044 (2022), Timepix4; Krummenacher, NIM A 305 (1991) 527.

## Circuit (`dut/dut.cir`)

```text
pad ─ CSA (cascoded NMOS input, MIM Cf) ─ csa_out ─┬─ disc stage 1: NMOS pair, diode loads ← trim DAC (5 bit)
        └── Krummenacher feedback (vfbk)            └─ stage 2: mirror-loaded pair ─ stage 3: PMOS + sink
                                                        ─ buffer ─ XOR pol ─ out
```

- **CSA.** NMOS input (4/0.5 µm, 2 fingers) with cascode and PMOS load
  (`ipre`). The baseline is set by `vfbk`. Krummenacher feedback returns the
  output at constant current `ikrum/2` (linear discharge, so ToT is linear in
  charge) and sinks detector leakage through a slow loop. The loop's diode
  and sink are 0.5/30 µm (three 10 µm devices in series) so they still mirror
  at a few nA in ff at 60 °C, and the baseline stays within 2 mV of `vfbk`
  over PVT. Holes and electrons
  use the same CSA; only `vfbk` moves (0.40 V for electrons, which swing up,
  and 0.80 V for holes, which swing down).
- **Discriminator.** Stage 1 is a low-gain preamp with diode loads. Its
  outputs are low impedance, so the trim currents only shift `d1 − d2`
  instead of changing how fast the stage responds to a pulse. With a mirror
  load here (the first version), the pulse-domain trim step was nonlinear
  and two to three times larger than the DC shift predicted. Stage 2 is a
  mirror-loaded pair. Stage 3 is a PMOS common-source stage with a
  bias-limited sink, so the logic never sees the ~0.5 V low level of stage 2
  (that cost 9.5 µA crowbar current in holes mode at ff, 60 °C).
- **Trim DAC.** Binary-weighted unit sinks (`itrim` LSB, 31 units total),
  each steered to `d1` or `d2` by a trim bit. The total current does not
  depend on the code. Higher codes lower the electron threshold and raise
  the hole threshold.
- **Polarity.** `out = hit XOR pol` (transmission-gate XOR). The analog chain
  is identical for both polarities.

### Periphery interface (`tb/pixel.cir`)

The pixel receives only gate voltages and DC levels, as in a column-shared
bias scheme:

| Pixel pin | Source in the periphery | Design parameter |
| :--- | :--- | :--- |
| `vbp_pre`, `vbp_krum` | current DAC into a PMOS diode (`column_bias`) | `ipre` = 2 µA, `ikrum` = 5 nA |
| `vbn_disc`, `vbn_trim` | current DAC into an NMOS diode | `idisc` = 1 µA, `itrim` = 6 nA |
| `vcasc`, `vfbk`, `vthr` | voltage DACs | `vcasc` = 0.5 V, `vfbk_e/h`, `vthr` |
| `b0`..`b4`, `pol` | pixel configuration latches | trim code, polarity |

The column diodes are shared by all pixels of a column, so they carry no
pixel mismatch (`mm_ok=0`). The periphery has its own supply (`Vddp`), and P1
and P2 count only the pixel supply `Vdda`.

## Threshold equalization

1. **Global threshold.** One `vthr` per chip: `threshold_dac` bisects `vthr`
   (from 1 mV to 0.4 V beyond the measured CSA baseline) until the nominal
   pixel at trim code 16 just fires on a 2 ns charge pulse of the target
   energy. In Monte Carlo, all pixels share the value from the nominal tt
   pixel (`calibration()` in `measures.py`). In corners, it is recalibrated.
2. **Per-pixel trim (test pulses).** For each Monte Carlo pixel,
   `equalized_code` binary-searches the trim code at which a pulse of exactly
   the target energy starts to fire. It then keeps that code or its
   neighbour, whichever has the closer measured threshold.
3. **Reported.** U1 to U4: threshold error at code 16. R1 to R4: error at the
   chosen code (1 σ over 50 pixels). C1 to C4: worst margin of the target
   inside the code 0 to 31 range. S1: mean trim step on the nominal pixel.

The same `itrim`, `ikrum` and `vfbk` serve both thresholds; only `vthr`
changes. The trim LSB DAC (`itrim`) would be the knob to trade range against
step size.

## Run

```bash
cd examples/ihp_pixel_fe
../../venv/bin/averif run --profile smoke       # P1, H1                      ~10 s
../../venv/bin/averif run --profile opt         # + nominal performance       ~40 s
../../venv/bin/averif run --tags mc             # equalization, 4 × 50 pixels ~25 min (32 jobs)
../../venv/bin/averif run --profile signoff     # everything incl. PVT       ~26 min
../../venv/bin/python -m pytest tests           # measures on SyntheticContext
```

ngspice is the project default (`project.toml`). The same `.cir` benches and
analyses also run under `--sim spectre` where that engine is available.

Published ngspice signoff scorecard, including the RNL schematics
(`pixel_fe`, `pre_amp`, `comparator`, `pixel_trim_dac`):

- [ngspice](reports/ngspice_signoff/scorecard.md) — **FAIL**

## Results

Numbers below are the `--profile signoff` scorecard worst case (29 checks).

| Check | Quantity | ngspice | Limit |
| :--- | :--- | ---: | :--- |
| P1 | pixel analog current, worst polarity | 4.20 µA | < 8 µA |
| P2 | current over PVT (worst: holes, ff, 60 °C) | 4.45 µA | < 8 µA |
| G1 | charge gain at 5 keV | 31.8 µV/e⁻ | info |
| A1 | amplitude at 40 keV, worst polarity | 372 mV | info |
| L1 | gain deviation up to 40 keV, worst polarity | 0.07 | < 0.10 |
| K1 | peaking time at 10 keV | 31.7 ns | info |
| N1 | ENC, worst of 50 / 100 fF | 406 eV | < 500 eV |
| N2 | ENC at 50 fF over PVT (worst: ff, 60 °C) | 342 eV | < 500 eV |
| H1 to H5 | 10 keV fires and 2 keV does not at 3 keV; 40 keV fires at 30 keV; PVT | PASS | |
| T1 | ToT at 40 keV, worst polarity | 696 ns | info |
| T2 | smallest ToT step on the 4 to 40 keV ladder | 34.4 ns | > 0 |
| D1 | time of arrival, worst energy | 63 ns | info |
| S1 | trim LSB, worst of 3 / 30 keV | 186 eV | info |
| U1 to U4 | untrimmed σ: 3 keV e, 3 keV h, 30 keV e, 30 keV h | 573, 462, 496, 419 eV | info |
| R1 to R4 | trimmed σ, same order | **323** (FAIL), 34, 41, 37 eV | < 300 eV |
| C1 to C4 | smallest trim margin over 50 pixels | not evaluated, 0.85, 0.87, 0.78 keV | > 0 |

ngspice **FAIL** is one Monte Carlo pixel. Sample 33 is 2.26 keV low at the
3 keV electron threshold after trimming, which pulls R1 to 323 eV. Sample 19
does not bracket a threshold search, so C1 is not evaluated. The other trimmed
sigmas stay near one trim LSB.

## Assumptions and limits

- ENC is the CSA output noise referred to the input. The discriminator's own
  noise and the threshold DAC noise are not included.
- MIM capacitors stay typical in the process corners (local mismatch is on in
  Monte Carlo).
- No layout parasitics, no substrate or supply coupling, no detector
  ballistic deficit (2 ns triangular charge pulse).
- Monte Carlo is local mismatch only (`variations="mismatch"`); global
  process is covered by the tt/ss/ff corners, where the threshold is
  recalibrated.
