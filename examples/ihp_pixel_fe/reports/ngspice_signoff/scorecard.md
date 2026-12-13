# Scorecard: pixel_fe — **PASS**

- **Invocation:** `20261213-221255_pixel_fe_run`
- **Engine:** `ngspice`
- **Simulations this invocation:** 15365
- **Wall clock:** 1288.751 s
- **Summary:** 19 PASS, 0 FAIL, 0 NOT EVALUATED, 0 NOT USABLE, 10 INFO

## Schematics

### pixel_fe

![pixel_fe](assets/schematic_pixel_fe.svg)

### pre_amp

![pre_amp](assets/schematic_pre_amp.svg)

### comparator

![comparator](assets/schematic_comparator.svg)

### pixel_trim_dac

![pixel_trim_dac](assets/schematic_pixel_trim_dac.svg)

## Simulation Parameters

| Parameter | Value |
| :--- | ---: |
| `temperature` | 27 |
| `vdd` | 1.2 |
| `ipre` | 2u |
| `ikrum` | 5n |
| `idisc` | 1u |
| `itrim` | 6n |
| `cbias` | 220f |
| `vcasc` | 500m |
| `vfbk_e` | 400m |
| `vfbk_h` | 800m |
| `vfbk` | 400m |
| `vthr` | 430m |
| `pol` | 0 |
| `b0` | 0 |
| `b1` | 0 |
| `b2` | 0 |
| `b3` | 0 |
| `b4` | 1.2 |
| `cdet` | 50f |
| `ileak` | 0 |
| `iqin` | 0 |
| `cload` | 5f |
| `tstop` | 300n |

## Overview

The number is the worst point against the limit, or the extreme for an informative check.

### Limited

| Status | ID | Requirement | Simulator | Worst | Limit | Margin | Worst Condition |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| **PASS** | **C1** | Every pixel inside the trim range, 3 keV threshold, electrons | `ngspice` | **1.45 keV** | `> 0 eV` | — | `corner=mc` |
| **PASS** | **C2** | Every pixel inside the trim range, 3 keV threshold, holes | `ngspice` | **864.53 eV** | `> 0 eV` | — | `corner=mc` |
| **PASS** | **C3** | Every pixel inside the trim range, 30 keV threshold, electrons | `ngspice` | **919.04 eV** | `> 0 eV` | — | `corner=mc` |
| **PASS** | **C4** | Every pixel inside the trim range, 30 keV threshold, holes | `ngspice` | **829.01 eV** | `> 0 eV` | — | `corner=mc` |
| **PASS** | **T2** | ToT increases monotonically from 4 to 40 keV | `ngspice` | **34.27 ns** | `> 0 s` | — | `corner=tt`, `polarity=e` |
| **PASS** | **N1** | ENC < 500 eV for detector capacitance up to 100 fF | `ngspice` | **384.41 eV** | `< 500 eV` | `+23.1%` | `corner=tt`, `cdet=100f`, `polarity=e` |
| **PASS** | **L1** | Gain deviation from 5 keV gain within 10 % up to 40 keV | `ngspice` | **0.07** | `< 0.1` | `+32.3%` | `corner=tt`, `polarity=h` |
| **PASS** | **N2** | ENC < 500 eV at 50 fF over PVT | `ngspice` | **322.25 eV** | `< 500 eV` | `+35.6%` | `corner=ff`, `temperature=60`, `polarity=e` |
| **PASS** | **P2** | Pixel analog current < 8 uA over PVT | `ngspice` | **4.45 uA** | `< 8 uA` | `+44.4%` | `corner=ff`, `temperature=60`, `polarity=h` |
| **PASS** | **P1** | Pixel analog current < 8 uA (Timepix4 analog budget ~7.5 uA) | `ngspice` | **4.20 uA** | `< 8 uA` | `+47.5%` | `corner=tt`, `polarity=h` |
| **PASS** | **R1** | Trimmed threshold dispersion < 300 eV (1 sigma), 3 keV threshold, electrons | `ngspice` | **53.38 eV** | `< 300 eV` | `+82.2%` | `corner=mc` |
| **PASS** | **R3** | Trimmed threshold dispersion < 300 eV (1 sigma), 30 keV threshold, electrons | `ngspice` | **43.81 eV** | `< 300 eV` | `+85.4%` | `corner=mc` |
| **PASS** | **R4** | Trimmed threshold dispersion < 300 eV (1 sigma), 30 keV threshold, holes | `ngspice` | **38.69 eV** | `< 300 eV` | `+87.1%` | `corner=mc` |
| **PASS** | **R2** | Trimmed threshold dispersion < 300 eV (1 sigma), 3 keV threshold, holes | `ngspice` | **33.83 eV** | `< 300 eV` | `+88.7%` | `corner=mc` |
| **PASS** | **H1** | 10 keV deposit fires the pixel at a 3 keV threshold | `ngspice` | **1.00** | `> 0.5` | `+100.0%` | `corner=tt`, `polarity=e`, `energy_keV=10`, `threshold_keV=3` |
| **PASS** | **H2** | 2 keV deposit does not fire the pixel at a 3 keV threshold | `ngspice` | **0.00** | `< 0.5` | `+100.0%` | `corner=tt`, `polarity=e`, `energy_keV=2`, `threshold_keV=3` |
| **PASS** | **H3** | 40 keV deposit fires the pixel at a 30 keV threshold | `ngspice` | **1.00** | `> 0.5` | `+100.0%` | `corner=tt`, `polarity=e`, `energy_keV=40`, `threshold_keV=30` |
| **PASS** | **H4** | 10 keV deposit fires at a recalibrated 3 keV threshold over PVT | `ngspice` | **1.00** | `> 0.5` | `+100.0%` | `corner=ff`, `temperature=27`, `polarity=h`, `energy_keV=10`, `threshold_keV=3` |
| **PASS** | **H5** | 2 keV deposit stays below a recalibrated 3 keV threshold over PVT | `ngspice` | **0.00** | `< 0.5` | `+100.0%` | `corner=ff`, `temperature=-20`, `polarity=e`, `energy_keV=2`, `threshold_keV=3` |

### Informative

| Status | ID | Requirement | Simulator | Extreme | Limit | Margin | Worst Condition |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| **INFO** | **A1** | CSA pulse amplitude up to 40 keV | `ngspice` | **372.41 mV** | — | — | `corner=tt`, `energy_keV=40`, `polarity=h` |
| **INFO** | **D1** | Time of arrival (discriminator delay) versus energy | `ngspice` | **63.39 ns** | — | — | `corner=tt`, `energy_keV=4`, `polarity=e` |
| **INFO** | **G1** | Charge gain at 5 keV | `ngspice` | **31.83 uV/e** | — | — | `corner=tt`, `polarity=h` |
| **INFO** | **K1** | CSA peaking time at 10 keV | `ngspice` | **31.74 ns** | — | — | `corner=tt`, `polarity=e` |
| **INFO** | **S1** | Trim DAC step in energy (nominal pixel) | `ngspice` | **184.24 eV** | — | — | `corner=tt`, `threshold_keV=3`, `polarity=e` |
| **INFO** | **T1** | Time over threshold, 4 to 40 keV | `ngspice` | **695.88 ns** | — | — | `corner=tt`, `energy_keV=40`, `polarity=e` |
| **INFO** | **U1** | Untrimmed threshold dispersion (1 sigma), 3 keV threshold, electrons | `ngspice` | **573.95 eV** | — | — | `corner=mc` |
| **INFO** | **U2** | Untrimmed threshold dispersion (1 sigma), 3 keV threshold, holes | `ngspice` | **462.10 eV** | — | — | `corner=mc` |
| **INFO** | **U3** | Untrimmed threshold dispersion (1 sigma), 30 keV threshold, electrons | `ngspice` | **495.04 eV** | — | — | `corner=mc` |
| **INFO** | **U4** | Untrimmed threshold dispersion (1 sigma), 30 keV threshold, holes | `ngspice` | **419.62 eV** | — | — | `corner=mc` |

## Figures

### P1: Distribution across conditions

![Distribution across conditions](assets/P1_summary.png)

### H1: Hit transients: CSA output and discriminator output

![Hit transients: CSA output and discriminator output](assets/H1_hit_transients_csa_output_and_discriminator_output.png)

### H2: Hit transients: CSA output and discriminator output

![Hit transients: CSA output and discriminator output](assets/H2_hit_transients_csa_output_and_discriminator_output.png)

### H3: Hit transients: CSA output and discriminator output

![Hit transients: CSA output and discriminator output](assets/H3_hit_transients_csa_output_and_discriminator_output.png)

### G1: Distribution across conditions

![Distribution across conditions](assets/G1_summary.png)

### A1: CSA output pulses (baseline subtracted)

![CSA output pulses (baseline subtracted)](assets/A1_csa_output_pulses_baseline_subtracted.png)

### A1: Gain linearity: amplitude per keV, relative to 5 keV

![Gain linearity: amplitude per keV, relative to 5 keV](assets/A1_gain_linearity_amplitude_per_kev_relative_to_5_kev.png)

### L1: Distribution across conditions

![Distribution across conditions](assets/L1_summary.png)

### K1: Worst-case waveform (corner=tt, polarity=e)

![Worst-case waveform (corner=tt, polarity=e)](assets/K1_waveform.png)

### N1: CSA output noise density (worst case)

![CSA output noise density (worst case)](assets/N1_csa_output_noise_density_worst_case.png)

### T1: Time over threshold versus energy

![Time over threshold versus energy](assets/T1_time_over_threshold_versus_energy.png)

### T2: Distribution across conditions

![Distribution across conditions](assets/T2_summary.png)

### D1: Worst-case waveform (corner=tt, energy_keV=4, polarity=e)

![Worst-case waveform (corner=tt, energy_keV=4, polarity=e)](assets/D1_waveform.png)

### S1: Distribution across conditions

![Distribution across conditions](assets/S1_summary.png)

### U1: Threshold dispersion before trimming

![Threshold dispersion before trimming](assets/U1_threshold_dispersion_before_trimming.png)

### R1: Threshold dispersion after trimming

![Threshold dispersion after trimming](assets/R1_threshold_dispersion_after_trimming.png)

### C1: Monte Carlo distribution

![Monte Carlo distribution](assets/C1_summary.png)

### U2: Threshold dispersion before trimming

![Threshold dispersion before trimming](assets/U2_threshold_dispersion_before_trimming.png)

### R2: Threshold dispersion after trimming

![Threshold dispersion after trimming](assets/R2_threshold_dispersion_after_trimming.png)

### C2: Monte Carlo distribution

![Monte Carlo distribution](assets/C2_summary.png)

### U3: Threshold dispersion before trimming

![Threshold dispersion before trimming](assets/U3_threshold_dispersion_before_trimming.png)

### R3: Threshold dispersion after trimming

![Threshold dispersion after trimming](assets/R3_threshold_dispersion_after_trimming.png)

### C3: Monte Carlo distribution

![Monte Carlo distribution](assets/C3_summary.png)

### U4: Threshold dispersion before trimming

![Threshold dispersion before trimming](assets/U4_threshold_dispersion_before_trimming.png)

### R4: Threshold dispersion after trimming

![Threshold dispersion after trimming](assets/R4_threshold_dispersion_after_trimming.png)

### C4: Monte Carlo distribution

![Monte Carlo distribution](assets/C4_summary.png)

### P2: Distribution across conditions

![Distribution across conditions](assets/P2_summary.png)

### N2: CSA output noise density (worst case)

![CSA output noise density (worst case)](assets/N2_csa_output_noise_density_worst_case.png)

### H4: Hit transients: CSA output and discriminator output

![Hit transients: CSA output and discriminator output](assets/H4_hit_transients_csa_output_and_discriminator_output.png)

### H5: Hit transients: CSA output and discriminator output

![Hit transients: CSA output and discriminator output](assets/H5_hit_transients_csa_output_and_discriminator_output.png)

