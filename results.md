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

## DC offsets set the floor, and a DC blocker removes it (2026-12-15)

**Cause.** The FPGA block gets raw ADC codes with a small DC offset. The LMS update multiplies reference and residual, so the two offsets add a constant error to every weight update and the weights settle beside the best point.

**Test.** A DC offset was added to OUT1 (0.28 V tone) in 0.5 mV steps from −5 to 0 mV. The residual falls almost linearly to a minimum and its phase flips by about 180° behind it at 3, 5, 8.5 and 11 MHz. At 14.5 and 16.5 MHz the lowest point is at the edge of the range, so the flip is not shown there.

| Tone | No offset | Best point | at |
|---|---|---|---|
| 3 MHz | −44.6 dB | −93.5 dB | −4.5 mV |
| 5 MHz | −35.9 dB | −78.3 dB | −4.5 mV |
| 8.5 MHz | −43.8 dB | −84.7 dB | −4.5 mV |
| 11 MHz | −46.4 dB | −73.5 dB | −4.5 mV |
| 14.5 MHz | −46.7 dB | −85.8 dB | −5 mV (edge of the range) |
| 16.5 MHz | −45.3 dB | −62.0 dB | −5 mV (edge of the range) |

About 40 minutes earlier the best point was near −3 mV, so a fixed correction is not enough.

**Fix.** A first-order high-pass (4.9 kHz corner) on both inputs of the LMS block, register `dc_en`. Same bitstream, blocker off and on:

| Tone | `dc_en` 0 | `dc_en` 1 |
|---|---|---|
| 1 MHz | −47.1 dB | −93.3 dB |
| 3 MHz | −45.4 dB | −108.2 dB |
| 5 MHz | −37.6 dB | −91.0 dB |

**Whole band**, 25 tones from 1 to 17.5 MHz, OUT1 0.3 V, s_delay 19, mu_shift 2, reference filter on: −31.3 to −50.0 dB with the previous bitstream, −77 dB or better with the DC blocker. No stops.

![Cancellation vs frequency](results/2026-12-15/cancellation_vs_frequency.png)

**How to read these numbers.**

- They describe the tone only. With the blocker on, 0.00–0.21 codes are left, about the noise of the measurement in that bin, so the spread between −77 and −110 dB is not meaningful.
- Counting everything on IN2 (noise, harmonics), the RMS level drops by 31–42 dB. IN2 alone, with both outputs off, has about 12 codes RMS of noise. The largest remaining line is the second harmonic, up to 36 codes at 11.5 MHz; 13 codes of it are there with the canceller off.
- IN2 is also the error input of the loop, so crosstalk inside the board can hide a residual at node N. With the OUT1 resistor disconnected and the IN2 pin open, IN2 still picks up −48 to −50 dB of IN1 at 1–17 MHz. If all of that is inside the board, node N is only guaranteed to be about 42 dB down (estimate, node N was not measured independently). With the wire to N attached and the resistor still off, the pickup is −43 dB at 1 MHz and −25 dB at 17 MHz, so at higher frequencies most of it comes through the wiring; that part is a real voltage at N and is cancelled.
- Around 6.25 and 12.5 MHz two weights 10 samples apart cannot set the phase, so the plot leaves these bands out. With the `tap` register at 3, ten tones at 5.5–7 and 11.5–13.5 MHz reach −91 dB or better (`results/2026-12-15/cancel_tap3.json`).
- Leakage from OUT2 back to IN1 peaks at 0.92 near 24.5 MHz (0.06 after the reference filter). Mode 1 of the previous bitstream, which skips that filter, showed a 23.9 MHz line and was stopped. s_delay above 5 MHz is therefore the 1–5 MHz value, not a separate measurement.

## Several waves at once (2026-12-16)

AWC2 has two weights, enough for one tone. AWC3 has 16. Same wires and the same signals, OUT1 0.3 V peak in total. Each value is the drop of everything on IN2 in 0.5-6 MHz:

| Signal | AWC2 | AWC3 | AWC3, repeat | AWC3, all of IN2 |
|---|---|---|---|---|
| 3 MHz | −53.5 dB | −53.2 dB | −53.3 dB | −42.8 dB |
| 2 + 5 MHz | −6.1 dB | −50.7 dB | −50.6 dB | −39.8 dB |
| 1.3 + 3.7 MHz | −0.2 dB | −50.5 dB | −50.6 dB | −39.7 dB |
| 1.3 + 2.9 + 4.6 MHz | −0.1 dB | −48.9 dB | −48.5 dB | −38.3 dB |
| 1 + 1.9 + 2.8 + 3.7 + 4.6 MHz | 0.0 dB | −46.3 dB | −46.3 dB | −35.6 dB |
| 3 + 3.5 MHz | −8.0 dB | −50.0 dB | −50.3 dB | −39.6 dB |
| noise, 2.95-3.05 MHz | −27.8 dB | −44.6 dB | −44.9 dB | −35.5 dB |
| the same noise + 1.2 + 4.7 MHz | −0.1 dB | −44.8 dB | −44.5 dB | −35.3 dB |

![AWC2 and AWC3](results/2026-12-16/old_vs_new.png)

[Spectra before and after](results/2026-12-16/spectra_awc3.png). Each single tone drops by 75 dB or more. Five tones stayed at −46 dB for 133 s with steady weights.

- **No Fourier transform in the canceller.** It is time-domain LMS. The FFT is only in the measurement script.
- **The spacing of the weights matters.** With `tap` 4 the script stopped at five tones: a 117-code line appeared at 18-35 MHz. The filter memory is then too short to separate the tones, and exact cancellation would need weights that add up to 783 (calculated). With `tap` 8 the sum is 2 and the OUT2 to IN1 leakage loop has a gain of about 0.06. All AWC3 values above use `tap` 8, `mu_shift` 2.
- **The noise repeats every 131 us**, because OUT1 plays a buffer. The filter remembers about 1 us.
- **Wide noise is not solved**, see the noise widths below.
- A second AWC2 run at 3 MHz, at the end of its series, gave −43.3 dB instead of −53.5 dB. Its spectra show extra broadband noise around 7 MHz on IN2, with the canceller off as well, so it comes from outside the canceller.

### When the mixture changes

Canceller left on while the mixture is swapped (one, two, three, five, two close tones, one): −46.4 to −53.3 dB, the same as with a fresh start (`awc3_changing.py`). The output is silent for a moment at each swap.

Three tones at 1.5, 2.9 and 4.4 MHz that change all the time, 0.5-6 MHz:

| Change | Result |
|---|---|
| strength ±50 %, 7.6 thousand times a second | −45.2 dB |
| frequency ±20 kHz, same rate | −41.4 dB |
| frequency ±100 kHz, same rate | −32.2 dB |
| frequency ±300 kHz, same rate | −18.3 dB |
| frequency ±100 kHz and strength ±50 %, 31 thousand times a second | −27.4 dB |

The faster the change, the more is left. `awc3_external.py` is for a signal from an external generator; it has only been tried in simulation.

### Distorted waves and wider noise

AWC3, `tap` 8, 0.5-6 MHz. The waves have a 1 MHz fundamental and no harmonics above 5 MHz (`awc3_shapes.py`).

| Signal | Run 1 | Run 2 | Run 3 | Run 4 |
|---|---|---|---|---|
| square: 1, 3, 5 MHz | −54.2 dB | −43.1 dB | −43.7 dB | −45.3 dB |
| sawtooth: 1 to 5 MHz | −51.0 dB | −40.1 dB | −43.3 dB | −44.2 dB |
| pulses: 1 to 5 MHz, equal | −48.5 dB | −39.6 dB | −38.8 dB | −37.6 dB |
| noise 0.05 MHz wide | −49.2 dB | −39.4 dB | −37.9 dB | −39.3 dB |
| noise 0.1 MHz | −44.7 dB | −44.6 dB | | |
| noise 0.2 MHz | −43.9 dB | −44.0 dB | | |
| noise 0.5 MHz | −38.1 dB | −37.6 dB | | |
| noise 1 MHz | −28.7 dB | −29.8 dB | | |
| noise 2 MHz | −20.0 dB | | | |
| noise 4 MHz | −6.7 dB, stopped | | | |

![Cancellation against noise width](results/2026-12-16/noise_width.png)

- Wider noise is harder to predict over the loop delay, so it needs larger weights. These raise the gain of the OUT2 to IN1 leakage loop to 0.5 at 1 MHz, 1.0 at 2 MHz and 1.8 at 4 MHz (calculated from the measured weights; above 1 it may oscillate). The 4 MHz run ended with the weights at their limit. 1 MHz is the widest noise with some margin.
- The weaker runs of the first four signals are probably the same intermittent noise around 7 MHz. No spectra were saved for these runs, so this is an assumption. The level of the disturbance itself was the same within 0.2 codes.

## Limits

- The disturbance and the anti-wave come from the same board and clock. An independent source will be harder.
- Prototypes 1–3 cancel a signal that repeats. Live non-repeating noise needs the FPGA and a disturbance delayed by at least the loop latency (about 250 ns).
- These are wired measurements: one tone at 1–17.5 MHz, several tones and narrow noise at 1–5 MHz.
