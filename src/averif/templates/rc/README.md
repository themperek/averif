# RC low-pass

A 1 kHz low-pass filter using ngspice's built-in resistor and capacitor. No PDK,
no corner files, and no Verilog-A.

## First 5 minutes

```bash
# 1. Run the verification check and inspect the scorecard + Bode plot
averif run
averif show
# Open store/latest/assets/B1_waveform.png to see the -3 dB Bode plot

# 2. Break the spec on purpose and see why it failed
averif run --set r=2k
averif why B1

# 3. Explore an ad-hoc simulation and save a quick plot
averif sim --analysis ac --plot

# 4. Sweep R across 5 values and inspect the sensitivity table
averif sweep --vary r=500:2k:5
averif show

# 5. Pin a baseline and compare against a parameter change
averif run --as baseline
averif run --set r=1.05k --as tweaked
averif compare baseline tweaked
```

`B1` checks that the −3 dB bandwidth is 1 kHz ± 10 %.
