# Scorecard: pixel_fe — **FAIL**

- **Invocation:** `20261116-115212_pixel_fe_run`
- **Engine:** `ngspice`
- **Simulations this invocation:** 15496
- **Wall clock:** 3989.099 s
- **Filter:** `profile=signoff`
- **Summary:** 17 PASS, 1 FAIL, 1 NOT EVALUATED, 0 NOT USABLE, 10 INFO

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

| Status | ID | Requirement | Simulator | Measured | Limit | Margin | Worst Condition |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| **FAIL** | **R1** | Trimmed threshold dispersion < 300 eV (1 sigma), 3 keV threshold, electrons | `ngspice` | **323.41 eV** | `< 300 eV` | `-7.8%` | `corner=mc` |
| **NOT_EVALUATED** | **C1** | Every pixel inside the trim range, 3 keV threshold, electrons | `ngspice` | **—** | `> 0 eV` | — | — |
| **PASS** | **C2** | Every pixel inside the trim range, 3 keV threshold, holes | `ngspice` | **852.33 eV** | `> 0 eV` | — | `corner=mc` |
| **PASS** | **C3** | Every pixel inside the trim range, 30 keV threshold, electrons | `ngspice` | **873.26 eV** | `> 0 eV` | — | `corner=mc` |
| **PASS** | **C4** | Every pixel inside the trim range, 30 keV threshold, holes | `ngspice` | **783.23 eV** | `> 0 eV` | — | `corner=mc` |
| **PASS** | **T2** | ToT increases monotonically from 4 to 40 keV | `ngspice` | **34.38 ns** | `> 0 s` | — | `corner=tt`, `polarity=e` |
| **PASS** | **N1** | ENC < 500 eV for detector capacitance up to 100 fF | `ngspice` | **406.35 eV** | `< 500 eV` | `+18.7%` | `corner=tt`, `cdet=100f`, `polarity=e` |
| **PASS** | **L1** | Gain deviation from 5 keV gain within 10 % up to 40 keV | `ngspice` | **0.07** | `< 0.1` | `+31.6%` | `corner=tt`, `polarity=h` |
| **PASS** | **N2** | ENC < 500 eV at 50 fF over PVT | `ngspice` | **342.03 eV** | `< 500 eV` | `+31.6%` | `corner=ff`, `temperature=60`, `polarity=e` |
| **PASS** | **P2** | Pixel analog current < 8 uA over PVT | `ngspice` | **4.45 uA** | `< 8 uA` | `+44.4%` | `corner=ff`, `temperature=60`, `polarity=h` |
| **PASS** | **P1** | Pixel analog current < 8 uA (Timepix4 analog budget ~7.5 uA) | `ngspice` | **4.20 uA** | `< 8 uA` | `+47.5%` | `corner=tt`, `polarity=h` |
| **PASS** | **R3** | Trimmed threshold dispersion < 300 eV (1 sigma), 30 keV threshold, electrons | `ngspice` | **41.10 eV** | `< 300 eV` | `+86.3%` | `corner=mc` |
| **PASS** | **R4** | Trimmed threshold dispersion < 300 eV (1 sigma), 30 keV threshold, holes | `ngspice` | **36.99 eV** | `< 300 eV` | `+87.7%` | `corner=mc` |
| **PASS** | **R2** | Trimmed threshold dispersion < 300 eV (1 sigma), 3 keV threshold, holes | `ngspice` | **33.57 eV** | `< 300 eV` | `+88.8%` | `corner=mc` |
| **PASS** | **H1** | 10 keV deposit fires the pixel at a 3 keV threshold | `ngspice` | **1.00** | `> 0.5` | `+100.0%` | `corner=tt`, `polarity=e`, `energy_keV=10`, `threshold_keV=3` |
| **PASS** | **H2** | 2 keV deposit does not fire the pixel at a 3 keV threshold | `ngspice` | **0.00** | `< 0.5` | `+100.0%` | `corner=tt`, `polarity=e`, `energy_keV=2`, `threshold_keV=3` |
| **PASS** | **H3** | 40 keV deposit fires the pixel at a 30 keV threshold | `ngspice` | **1.00** | `> 0.5` | `+100.0%` | `corner=tt`, `polarity=h`, `energy_keV=40`, `threshold_keV=30` |
| **PASS** | **H4** | 10 keV deposit fires at a recalibrated 3 keV threshold over PVT | `ngspice` | **1.00** | `> 0.5` | `+100.0%` | `corner=ff`, `temperature=-20`, `polarity=h`, `energy_keV=10`, `threshold_keV=3` |
| **PASS** | **H5** | 2 keV deposit stays below a recalibrated 3 keV threshold over PVT | `ngspice` | **0.00** | `< 0.5` | `+100.0%` | `corner=ff`, `temperature=27`, `polarity=h`, `energy_keV=2`, `threshold_keV=3` |
| **INFO** | **A1** | CSA pulse amplitude up to 40 keV | `ngspice` | **372.19 mV** | — | — | `corner=tt`, `energy_keV=40`, `polarity=h` |
| **INFO** | **D1** | Time of arrival (discriminator delay) versus energy | `ngspice` | **63.39 ns** | — | — | `corner=tt`, `energy_keV=4`, `polarity=e` |
| **INFO** | **G1** | Charge gain at 5 keV | `ngspice` | **31.79 uV/e** | — | — | `corner=tt`, `polarity=h` |
| **INFO** | **K1** | CSA peaking time at 10 keV | `ngspice` | **31.74 ns** | — | — | `corner=tt`, `polarity=e` |
| **INFO** | **S1** | Trim DAC step in energy (nominal pixel) | `ngspice` | **185.76 eV** | — | — | `corner=tt`, `threshold_keV=3`, `polarity=e` |
| **INFO** | **T1** | Time over threshold, 4 to 40 keV | `ngspice` | **695.53 ns** | — | — | `corner=tt`, `energy_keV=40`, `polarity=e` |
| **INFO** | **U1** | Untrimmed threshold dispersion (1 sigma), 3 keV threshold, electrons | `ngspice` | **573.32 eV** | — | — | `corner=mc` |
| **INFO** | **U2** | Untrimmed threshold dispersion (1 sigma), 3 keV threshold, holes | `ngspice` | **462.48 eV** | — | — | `corner=mc` |
| **INFO** | **U3** | Untrimmed threshold dispersion (1 sigma), 30 keV threshold, electrons | `ngspice` | **496.43 eV** | — | — | `corner=mc` |
| **INFO** | **U4** | Untrimmed threshold dispersion (1 sigma), 30 keV threshold, holes | `ngspice` | **418.58 eV** | — | — | `corner=mc` |

## Failing & Attention Items

- **R1** FAIL: Trimmed threshold dispersion < 300 eV (1 sigma), 3 keV threshold, electrons
- **C1** NOT_EVALUATED: Every pixel inside the trim range, 3 keV threshold, electrons — threshold_energy endpoints do not bracket a transition

## Figures

### H1: Hit transients: CSA output and discriminator output

![Hit transients: CSA output and discriminator output](assets/H1_hit_transients_csa_output_and_discriminator_outp.png)

### H2: Hit transients: CSA output and discriminator output

![Hit transients: CSA output and discriminator output](assets/H2_hit_transients_csa_output_and_discriminator_outp.png)

### H3: Hit transients: CSA output and discriminator output

![Hit transients: CSA output and discriminator output](assets/H3_hit_transients_csa_output_and_discriminator_outp.png)

### A1: CSA output pulses (baseline subtracted)

![CSA output pulses (baseline subtracted)](assets/A1_csa_output_pulses_baseline_subtracted.png)

### A1: Gain linearity: amplitude per keV, relative to 5 keV

![Gain linearity: amplitude per keV, relative to 5 keV](assets/A1_gain_linearity_amplitude_per_kev_relative_to_5_k.png)

### N1: CSA output noise density (worst case)

![CSA output noise density (worst case)](assets/N1_csa_output_noise_density_worst_case.png)

### T1: Time over threshold versus energy

![Time over threshold versus energy](assets/T1_time_over_threshold_versus_energy.png)

### U1: Threshold dispersion before trimming

![Threshold dispersion before trimming](assets/U1_threshold_dispersion_before_trimming.png)

### R1: Threshold dispersion after trimming

![Threshold dispersion after trimming](assets/R1_threshold_dispersion_after_trimming.png)

### U2: Threshold dispersion before trimming

![Threshold dispersion before trimming](assets/U2_threshold_dispersion_before_trimming.png)

### R2: Threshold dispersion after trimming

![Threshold dispersion after trimming](assets/R2_threshold_dispersion_after_trimming.png)

### U3: Threshold dispersion before trimming

![Threshold dispersion before trimming](assets/U3_threshold_dispersion_before_trimming.png)

### R3: Threshold dispersion after trimming

![Threshold dispersion after trimming](assets/R3_threshold_dispersion_after_trimming.png)

### U4: Threshold dispersion before trimming

![Threshold dispersion before trimming](assets/U4_threshold_dispersion_before_trimming.png)

### R4: Threshold dispersion after trimming

![Threshold dispersion after trimming](assets/R4_threshold_dispersion_after_trimming.png)

### N2: CSA output noise density (worst case)

![CSA output noise density (worst case)](assets/N2_csa_output_noise_density_worst_case.png)

### H4: Hit transients: CSA output and discriminator output

![Hit transients: CSA output and discriminator output](assets/H4_hit_transients_csa_output_and_discriminator_outp.png)

### H5: Hit transients: CSA output and discriminator output

![Hit transients: CSA output and discriminator output](assets/H5_hit_transients_csa_output_and_discriminator_outp.png)

