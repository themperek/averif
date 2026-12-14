# Scorecard: cmos_inverter — **PASS**

- **Invocation:** `20261214-121453_cmos_inverter_run`
- **Engine:** `ngspice`
- **Simulations this invocation:** 3
- **Wall clock:** 1.592 s
- **Summary:** 3 PASS, 0 FAIL, 0 NOT EVALUATED, 0 NOT USABLE, 0 INFO

## Schematic

![Schematic (dut.cir)](assets/schematic.svg)

## Simulation Parameters

| Parameter | Value |
| :--- | ---: |
| `temperature` | 27 |
| `vdd` | 1.8 |
| `cload` | 20f |
| `tstop` | 1.6n |

## Overview

The number is the worst point against the limit, or the extreme for an informative check.

| Status | ID | Requirement | Simulator | Worst | Limit | Margin | Worst Condition |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| **PASS** | **T1** | Output rise time < 100 ps | `ngspice` | **69.23 ps** | `< 100 ps` | `+30.8%` | `corner=ss` |
| **PASS** | **T2** | Output fall time < 100 ps | `ngspice` | **66.74 ps** | `< 100 ps` | `+33.3%` | `corner=ss` |
| **PASS** | **T3** | Propagation delay (worst of rising/falling 50% edges) < 100 ps | `ngspice` | **53.83 ps** | `< 100 ps` | `+46.2%` | `corner=ss` |

## Figures

### T1: Output rising edge zoomed: IN vs OUT across corners, per-corner 10%/90% lines and rise times

![Output rising edge zoomed: IN vs OUT across corners, per-corner 10%/90% lines and rise times](assets/T1_output_rising_edge_zoomed_in_vs_out_across_corners_per_corne.png)

### T2: Output falling edge zoomed: IN vs OUT across corners, per-corner 90%/10% lines and fall times

![Output falling edge zoomed: IN vs OUT across corners, per-corner 90%/10% lines and fall times](assets/T2_output_falling_edge_zoomed_in_vs_out_across_corners_per_corn.png)

### T3: Worst-case waveform (corner=ss)

![Worst-case waveform (corner=ss)](assets/T3_waveform.png)

