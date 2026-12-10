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

**Known problem at 4.5–5 MHz (fixed below).** The weights ran to their limit and a 24–25 MHz oscillation clipped IN2, for any adaptation step. At 25 MHz the 10-sample tap spacing is exactly two periods, so the filter gain there is w0 + w1. At 3 MHz (w0 + w1 = 1.09) a small 24 MHz component already appeared (17–41 codes), at 4 MHz (w0 + w1 = −0.36) it did not. OUT2 leaks into the reference input IN1 through the resistor network: 0.3 % at 1 MHz, 1.0 % at 5 MHz, rising with frequency.

## Reference filter, full 1–5 MHz (2026-12-10)

Fix for the 4.5–5 MHz problem above: a 5-sample moving average on the reference (IN1) inside the FPGA, ahead of the LMS history. Its response is zero at multiples of 25 MHz (Fs / 5), which removes the 24–25 MHz leakage component without touching the 1–5 MHz band it needs to cancel. It sits in front of the history buffer the weights are also computed from, so the s_delay calibration (OUT2 → IN2 analog loop) is unaffected — confirmed unchanged below.

**Loop latency**, re-measured with the new build: 126.5 ns = 15.8 samples, s_delay = 19 (same as 2026-12-09, within measurement repeatability).

**Cancellation** (s_delay 19, mu_shift 2, filter on):

| Tone | Block off | Block on | Cancellation |
|---|---|---|---|
| 1 MHz | 1291.3 codes | 5.0 codes | −48.3 dB |
| 2 MHz | 1296.7 codes | 4.9 codes | −48.4 dB |
| 3 MHz | 1304.8 codes | 6.3 codes | −46.3 dB |
| 4 MHz | 1316.0 codes | 9.8 codes | −42.6 dB |
| 4.5 MHz | 1323.4 codes | 12.8 codes | −40.3 dB |
| 5 MHz | 1330.7 codes | 17.2 codes | −37.8 dB |

No instability anywhere in 1–5 MHz, including 4.5 and 5 MHz where the board used to stop on an over-range warning. Target for this milestone (≥ 25 dB) is met across the whole band.

![Reference filter results](results/2026-12-10/fpga_filter_1-5MHz.png)

## Live tracking of a changing tone (2026-12-10)

The canceller stays on (mode 2) while the tone jumps 1 -> 2 -> 3 -> 4 -> 5 MHz, instead of switching off and on at each frequency:

| Tone | Right after the jump | ~1 s later |
|---|---|---|
| 1 MHz | 4.9 codes | 5.0 codes |
| 2 MHz | 4.8 codes | 4.8 codes |
| 3 MHz | 6.0 codes | 6.0 codes |
| 4 MHz | 9.4 codes | 9.5 codes |
| 5 MHz | 17.4 codes | 17.0 codes |

Essentially the same levels as the dedicated off/on measurement above (4.97 / 4.90 / 6.30 / 9.79 / 17.18 codes) - the weights re-converge faster than the roughly 0.1-0.4 s averaging window used here, with no instability anywhere in the band.

## Before/after video (2026-12-10)

A short video at 3 MHz, straight from SCPI captures (IN1 reference on top, IN2 residual below), switching the canceller on partway through. Red Pitaya's browser oscilloscope would overwrite our FPGA bitstream if opened, so this reads the same way the other scripts here do (`awc_demo.py`). Captures are slower than video frame rates (about 1 per second, the ASCII SCPI transfer is the limit), so the video is a time-lapse rather than a smooth scope trace, but the effect is clear: IN2 drops from full amplitude to near the noise floor within one second of switching on.

[demo_3mhz.mp4](results/2026-12-10/demo_3mhz.mp4)

## Limits

- The disturbance and the anti-wave come from the same board and clock. An independent source will be harder.
- Prototypes 1–3 cancel a signal that repeats. Live non-repeating noise needs the FPGA and a disturbance delayed by at least the loop latency (about 250 ns).
- These are wired measurements at 1–5 MHz.
