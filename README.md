# Red Pitaya adaptive canceller

Real-time cancellation of an interfering signal with an adaptive filter, on a Red Pitaya STEMlab 125-14 (Zynq 7010, 14-bit, 125 MS/s). One output plays a disturbance, a second output plays the anti-wave, and the inputs measure what is left.

| Stage | Where it runs | Result |
|---|---|---|
| Prototype 1: known tone | PC over SCPI, measured on the board | −71 to −77 dB at 1–5 MHz |
| Prototype 2: unknown tone | PC over SCPI, measured on the board | −61 to −70 dB on the first computed anti-wave |
| Prototype 3: random noise 1–5 MHz | PC over SCPI, measured on the board | −46 to −50 dB |
| LMS canceller in Verilog | Simulation | −40 to −46 dB, retunes in under 0.2 ms |
| LMS canceller in the FPGA | Red Pitaya, real time, one tone | −31 to −50 dB across 1–17.5 MHz |
| The same with a DC blocker | Red Pitaya, real time, one tone | tone 77 dB down or more, at or near the measurement floor; 31–42 dB counting all noise and harmonics. Measured on IN2; crosstalk limits what can be claimed for the node itself to about 42 dB |
| 16-weight LMS canceller (AWC3) | Red Pitaya, real time, up to 5 tones at once, or 100 kHz wide noise | −45 to −53 dB in 0.5–6 MHz; 35–43 dB counting all noise on IN2 |

![Cancellation vs frequency](results/2026-12-15/cancellation_vs_frequency.png)

Bands around 6.25 and 12.5 MHz are left out, see [results.md](results.md) for details and limits.

## Hardware

Two 1 kΩ resistors sum OUT1 (disturbance) and OUT2 (anti-wave) at node N. Both input jumpers on LV.

```
Prototypes 1 and 2               Prototype 3 and FPGA
OUT1 -- 1k --+                   OUT1 --+-- wire ------> IN1  (reference)
             N --> IN1                  +-- 1k --+
OUT2 -- 1k --+                   OUT2 ---- 1k ---N ----> IN2  (residual)
```

## Files

| Path | Content |
|---|---|
| `awc_wired_proto.py` | Prototype 1: known frequency, searches for the best anti-wave |
| `awc_listen_proto.py` | Prototype 2: detects an unknown tone, computes the anti-wave |
| `awc_feedforward_proto.py` | Prototype 3: random noise, IN1 listens and IN2 measures the residual |
| `fpga/awc_lms.v` | Real-time canceller: two weights, delayed LMS, DC blocker |
| `fpga/tb_awc_lms.v` | Test bench: the tone changes amplitude, phase and frequency |
| `fpga/awc_fir_lms.v`, `fpga/rp/awc3_sys.v` | Canceller with 16 weights for several tones at once, and its wrapper |
| `fpga/rp/tb_awc3_loop.v` | Closed-loop test of AWC3 next to AWC2 (takes about half an hour) |
| `fpga/plot_multitone.py` | Compares AWC2 and AWC3 results |
| `awc3_multitone.py` | Several tones and noise at once, on AWC2 or AWC3 |
| `awc3_changing.py` | Mixtures that change while the canceller is on |
| `awc3_shapes.py`, `fpga/plot_noise_width.py` | Distorted waves and noise of growing width |
| `awc3_external.py` | Signal from an external generator (not yet tried with one) |
| `fpga/plot_sim.py` | Plots the test bench CSV |
| `fpga/rp/awc_sys.v` | Red Pitaya wrapper in place of the PID block, registers at 0x40300000 |
| `fpga/rp/tb_awc_sys.v` | Register and mode test for the wrapper |
| `fpga/rp/tb_awc_loop.v` | The wrapper in a closed loop with DC offsets, noise and leakage |
| `fpga/rp/make_project.sh` | Creates `prj/awc` in a RedPitaya-FPGA checkout (branch `Release-2026.1`) |
| `awc_fpga_test.py` | Loads a bitstream and tests the FPGA block on the board: generator, loop latency, cancellation |
| `awc_sweep.py` | Measurements up to 17.5 MHz (leakage up to 30 MHz) and the DC-offset test, with automatic stops; `--sim` runs a board model |
| `awc2_sweep.py` | `awc_sweep.py` for the build with the DC blocker (block ID AWC2) |
| `awc_ctl.py` | Quick register control on the board (mode, s_delay, mu_shift, filt_en) without a full measurement |
| `awc_demo.py` | Records a before/after video straight from SCPI captures, switching the block on partway through |
| `fpga/plot_board.py` | Plots the on-board latency and cancellation results |
| `fpga/plot_band.py` | Plots cancellation vs frequency for two builds |
| `fpga/check_timing.tcl` | Vivado build for the Zynq 7010 at 125 MHz, resource and timing reports |
| `.github/workflows/verilog-tests.yml` | Runs the three test benches and the board model on GitHub Actions |
| `results/` | Raw results (`.json`, `.csv`) and plots |

## Usage

Python needs numpy and matplotlib. The scripts refuse more than 0.5 V, need `--allow-high` above 5 MHz, and stop before the inputs clip.

```bash
python3 awc_wired_proto.py --sim                          # no board needed
python3 awc_wired_proto.py --host <ip> --check            # test the connection
python3 awc_wired_proto.py --host <ip> --freq 3e6 --amp 0.3
```

The SCPI server must be enabled in the board's web interface.

FPGA simulation with Icarus Verilog, and the Vivado check (Vivado 2025.1):

```bash
cd fpga
iverilog -g2012 -o awc_lms.vvp awc_lms.v tb_awc_lms.v && vvp awc_lms.vvp +csv=awc_lms.csv
python3 plot_sim.py awc_lms.csv
vivado -mode batch -source check_timing.tcl
```

On the board (SSH key login as root, SCPI server running; never restart it while our bitstream is loaded, it reloads v0.94):

```bash
python3 awc_fpga_test.py load --bit awc.bit.bin     # program the FPGA, check the ID register
python3 awc_fpga_test.py delay --freqs 1,1.5,2,2.5,3,3.5,4,4.5,5
python3 awc_fpga_test.py cancel --s-delay 19 --freqs 1,2,3,4
python3 awc_fpga_test.py restore                     # back to the factory v0.94
```

`awc_fpga_test.py`, `awc_ctl.py` and `awc_demo.py` accept only the older AWC1 build. The current Verilog builds AWC2:

```bash
python3 awc2_sweep.py load awc2.bin
python3 awc2_sweep.py cancel --freqs 1,3,5 --s-delay 19 --dc-en 1
```

Quick register control without a full measurement (AWC1):

```bash
python3 awc_ctl.py status            # mode, s_delay, mu_shift, filt_en, weights
python3 awc_ctl.py on                # mode 2, cancellation running
python3 awc_ctl.py off               # mode 0, OUT2 silent
python3 awc_ctl.py set mu_shift 3
```

A before/after video, straight from SCPI captures (Red Pitaya's own browser oscilloscope would overwrite our bitstream if opened, see `awc_demo.py` for why):

```bash
python3 awc_demo.py --freq 3e6 --off-s 5 --on-s 10 --out demo.mp4
```
