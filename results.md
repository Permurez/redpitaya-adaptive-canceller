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

## Limits

- The disturbance and the anti-wave come from the same board and clock. An independent source will be harder.
- Prototypes 1–3 cancel a signal that repeats. Live non-repeating noise needs the FPGA and a disturbance delayed by at least the loop latency (about 250 ns).
- These are wired measurements at 1–5 MHz.
