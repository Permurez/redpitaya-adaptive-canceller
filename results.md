# Results

All hardware results are from a Red Pitaya STEMlab 125-14, OS 3.00-57, with the resistor adder on jumper wires. Cancellation is the residual power with the anti-wave on, relative to the disturbance alone.

## Prototype 1: known tone (2026-12-03)

| Frequency | Measurement floor | Plain 180° inversion | Adaptive |
|---|---|---|---|
| 1 MHz | −82.5 dB | −25.7 dB | −74.6 dB |
| 3 MHz, three runs | −81.7 / −83.3 / −77.5 dB | −16.2 dB | −70.7 / −75.9 / −72.8 dB |
| 5 MHz | −77.5 dB | −11.8 dB | −76.9 dB |

- After 5 minutes without re-adapting: −76.4 dB.
- With OUT2 switched off the disturbance returns in full (0.0 dB).
- The first run gave only −4.1 dB because the OUT2 path was about 4.5 times too weak. Replacing the resistors fixed it.

![Prototype 1 at 3 MHz](results/2026-12-03/awc_proto_20261203_182143.png)

## Prototype 2: unknown tone (2026-12-03)

| Detected frequency | First computed anti-wave | After 2 corrections |
|---|---|---|
| 3.601 MHz | −61.5 dB | −69.1 dB |
| 1.038 MHz | −66.2 dB | −66.1 dB |
| 2.167 MHz | −70.3 dB | −68.9 dB |
| 1.167 MHz | −60.8 dB | −65.1 dB |
| 2.319 MHz | −64.8 dB | −69.7 dB |

![Prototype 2](results/2026-12-03/awc_listen_20261203_230956.png)

## Prototype 3: random noise 1–5 MHz (2026-12-03)

Five random signals, −46.3 to −50.3 dB. Measurement floor 0.56 codes rms. Each random waveform repeats every 131 µs while the PC computes, so this is not live noise.

![Prototype 3](results/2026-12-03/awc_feedforward_20261203_232606.png)

## LMS canceller in Verilog (2026-12-04, simulation)

The tone changes every 400 µs. Simulated ADC noise and a 31-sample OUT2 → IN2 latency.

| Change | Residual | Below −25 dB after |
|---|---|---|
| Start, 3 MHz | −45.6 dB | 24 µs |
| Amplitude halved | −39.6 dB | 8 µs |
| Louder, phase +90° | −45.6 dB | 8 µs |
| Jump to 1 MHz | −41.9 dB | 160 µs |
| Jump to 5 MHz | −43.2 dB | 96 µs |
| Sweep 2.0 → 2.2 MHz | −42.6 dB | 36 µs |
| Canceller off (control) | 0.0 dB | — |

The latency setting must be within about ±4 samples (32 ns). With an 8-sample error the 5 MHz tone is not cancelled.

![Simulation](results/2026-12-04/awc_lms.png)

Vivado 2025.1 build for the Zynq 7010 at 125 MHz (module alone, no Red Pitaya project): 328 LUTs (1.9 %), 198 registers, 4 DSP blocks, worst slack +0.013 ns. The margin is too small, so the output stage needs another pipeline stage before it goes into the full design.

## LMS canceller on the board (2026-12-09)

First run of the Verilog canceller in the FPGA. The board generator plays a 0.3 V tone on OUT1, the canceller drives OUT2 in real time. Script: `awc_fpga_test.py`.

Wiring (both input jumpers LV):

```
              wire
OUT1 --+---------------------> IN1   (reference)
       |
      1k
       |
       N --------------------> IN2   (residual)
       |
      1k
       |
OUT2 --+
```

**Generator check.** Our build of the stock v0.94 project reports timing violations in the generator and the oscilloscope (also without our block). On the board it behaves like the factory bitstream: the same IN1/IN2 levels to 0.1 code and the same spurs (−53 to −59 dBc, at 25 and 50 MHz, present in the factory bitstream too).

**Loop latency.** Mode 1 copies IN1 to OUT2. The phase of the OUT2 → IN2 part at 1–5 MHz lies on a straight line: 130.5 ns = 16.3 samples, phase at 0 Hz 0.1° (no sign flip), gain 0.54–0.55. The register setting is latency + 3 = **19**. The default of 34 came from an older estimate and would not cancel.

**Cancellation** (s_delay 19, mu_shift 2):

| Tone | Block off | Block on | Cancellation |
|---|---|---|---|
| 1 MHz | 1292 codes | 5.5 codes | −47.4 dB |
| 2 MHz | 1297 codes | 5.2 codes | −47.9 dB |
| 3 MHz | 1305 codes | 5.8 codes | −47.0 dB |
| 4 MHz | 1316 codes | 9.1 codes | −43.2 dB |

Weights stayed constant for 40 s at 3 and 4 MHz.

![FPGA on the board](results/2026-12-09/awc_fpga_board.png)

**Known problem at 4.5–5 MHz.** The weights run to their limit and a 24–25 MHz oscillation clips IN2, for any adaptation step. At 25 MHz the 10-sample tap spacing is exactly two periods, so the filter gain there is w0 + w1. At 3 MHz (w0 + w1 = 1.09) a small 24 MHz component already appears (17–41 codes), at 4 MHz (w0 + w1 = −0.36) it does not. OUT2 leaks into the reference input IN1 through the resistor network: 0.3 % at 1 MHz, 1.0 % at 5 MHz, rising with frequency. Planned fix: a low-pass filter on the reference inside the FPGA, so nothing above about 10 MHz reaches the weights or OUT2.

## Limits

- The disturbance and the anti-wave come from the same board and clock. An independent source will be harder.
- Prototypes 1–3 cancel a signal that repeats. Live non-repeating noise needs the FPGA and a disturbance delayed by at least the loop latency (about 250 ns).
- These are wired measurements at 1–5 MHz.
