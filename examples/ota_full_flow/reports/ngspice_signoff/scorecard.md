# Scorecard: ota_5t — **INCOMPLETE**

- **Invocation:** `20261129-214501_ota_5t_run`
- **Engine:** `ngspice`
- **Simulations this invocation:** 698
- **Wall clock:** 12.789 s
- **Filter:** `profile=signoff`
- **Summary:** 11 PASS, 0 FAIL, 1 NOT EVALUATED, 0 NOT USABLE, 1 INFO

## Schematic

![Schematic (dut.cir)](assets/schematic.svg)

## Simulation Parameters

| Parameter | Value |
| :--- | ---: |
| `temperature` | 27 |
| `vdd` | 1.8 |
| `vcm` | 900m |
| `ibias` | 20u |
| `cload` | 2p |
| `vos` | 0 |
| `vstep` | 200m |
| `tstop` | 400n |

## Overview

The number is the worst point against the limit, or the extreme for an informative check.

### Limited

| Status | ID | Requirement | Simulator | Worst | Limit | Margin | Worst Condition |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| **NOT_EVALUATED** | **PM1** | Closed-loop unity-gain phase margin >= 60 deg (Spectre stb) | `ngspice` | **—** | `>= 60 deg` | — | — |
| **PASS** | **SR1** | Unity-gain slew rate > 4 V/us across corners | `ngspice` | **4.45 V/us** | `> 4 V/us` | `+11.4%` | `corner=ss` |
| **PASS** | **G1** | Open-loop DC gain >= 35 dB across temperature and load | `ngspice` | **42.36 dB** | `> 35 dB` | `+21.0%` | `corner=tt`, `temperature=125`, `cload=5p` |
| **PASS** | **P1** | Quiescent supply current within [25 uA, 60 uA] across corners | `ngspice` | **39.42 uA** | `in [25 uA, 60 uA]` | `+41.2%` | `corner=ss` |
| **PASS** | **PS1** | DC power-supply rejection ratio (PSRR) > 30 dB | `ngspice` | **44.24 dB** | `> 30 dB` | `+47.5%` | `corner=tt` |
| **PASS** | **N1** | Open-loop integrated output noise (10 Hz - 100 MHz) < 5 mVrms | `ngspice` | **2.54 mV** | `< 5 mV` | `+49.1%` | `corner=tt` |
| **PASS** | **O1** | Input offset voltage spread < 20 mV (1 sigma, local mismatch MC) | `ngspice` | **8.96 mV** | `< 20 mV` | `+55.2%` | `corner=mc` |
| **PASS** | **TS1** | Unity-gain 1% settling time < 200 ns at 2 pF load | `ngspice` | **74.37 ns** | `< 200 ns` | `+62.8%` | `corner=ss`, `cload=2p` |
| **PASS** | **OP1** | All MOS devices in saturation with Vds - Vdsat > 30 mV at nominal corner | `ngspice` | **51.93 mV** | `> 30 mV` | `+73.1%` | `corner=tt` |
| **PASS** | **D1** | Unity-gain 50% step delay (after Vos compensation) < 50 ns | `ngspice` | **12.58 ns** | `< 50 ns` | `+74.8%` | `corner=ss` |
| **PASS** | **B1** | Gain-bandwidth product > 5 MHz across supply/temperature pairs | `ngspice` | **8.90 MHz** | `> 5 MHz` | `+78.0%` | `corner=tt`, `vdd=1.6`, `temperature=125` |
| **PASS** | **CM1** | DC common-mode rejection ratio (CMRR) > 45 dB | `ngspice` | **95.26 dB** | `> 45 dB` | `+111.7%` | `corner=tt` |

### Informative

| Status | ID | Requirement | Simulator | Extreme | Limit | Margin | Worst Condition |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| **INFO** | **DC1** | Open-loop DC output swing (informative) | `ngspice` | **1.55 V** | — | — | `corner=tt` |

## Failing & Attention Items

- **PM1** NOT_EVALUATED (3/3): Closed-loop unity-gain phase margin >= 60 deg (Spectre stb) — ngspice cannot render Spectre-native testbench stb.scs (Spectre deck .scs); use --sim spectre or expect not_evaluated

## Figures

### P1: Distribution across conditions

![Distribution across conditions](assets/P1_summary.png)

### G1: Open-loop AC Bode response across temperature and load capacitance

![Open-loop AC Bode response across temperature and load capacitance](assets/G1_open_loop_ac_bode_response_across_temperature_and_load_capac.png)

### G1: Open-loop DC gain across temperature and load

| Corner | Temp (°C) | Cload (pF) | DC Gain (dB) |
| --- | --- | --- | --- |
| tt | -40 | 1 | 45.92 |
| tt | 27 | 1 | 44.24 |
| tt | 125 | 1 | 42.36 |
| tt | -40 | 5 | 45.92 |
| tt | 27 | 5 | 44.24 |
| tt | 125 | 5 | 42.36 |

### B1: Worst-case waveform (corner=tt, temperature=125, vdd=1.6)

![Worst-case waveform (corner=tt, temperature=125, vdd=1.6)](assets/B1_waveform.png)

### N1: Output noise spectral density and cumulative integrated RMS noise

![Output noise spectral density and cumulative integrated RMS noise](assets/N1_output_noise_spectral_density_and_cumulative_integrated_rms_.png)

### PS1: Worst-case waveform (corner=tt)

![Worst-case waveform (corner=tt)](assets/PS1_waveform.png)

### CM1: Worst-case waveform (corner=tt)

![Worst-case waveform (corner=tt)](assets/CM1_waveform.png)

### SR1: Worst-case waveform (corner=ss)

![Worst-case waveform (corner=ss)](assets/SR1_waveform.png)

### TS1: Worst-case waveform (corner=ss, cload=2p)

![Worst-case waveform (corner=ss, cload=2p)](assets/TS1_waveform.png)

### DC1: Open-loop DC transfer characteristic and output voltage swing

![Open-loop DC transfer characteristic and output voltage swing](assets/DC1_open_loop_dc_transfer_characteristic_and_output_voltage_swin.png)

### O1: Monte Carlo input-referred offset distribution (local Vth mismatch)

![Monte Carlo input-referred offset distribution (local Vth mismatch)](assets/O1_monte_carlo_input_referred_offset_distribution_local_vth_mis.png)

### O1: Monte Carlo input offset statistics

| Samples | Mean (mV) | Std 1σ (mV) | Min (mV) | Max (mV) |
| --- | --- | --- | --- | --- |
| 50 | -1.26 | 8.96 | -28.65 | +16.23 |

### D1: Unity-gain transient step response across corners (offset-compensated)

![Unity-gain transient step response across corners (offset-compensated)](assets/D1_unity_gain_transient_step_response_across_corners_offset_com.png)

### D1: Step delay summary by corner

| Corner | Min (ns) | Max (ns) |
| --- | --- | --- |
| ss | 12.58 | 12.58 |
| tt | 11.71 | 11.71 |

