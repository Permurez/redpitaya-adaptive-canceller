# Red Pitaya adaptive canceller

Real-time cancellation of an interfering signal with an adaptive filter, on a Red Pitaya STEMlab 125-14 (Zynq 7010, 14-bit, 125 MS/s). One output plays a disturbance, a second output plays the anti-wave, and the inputs measure what is left.

| Stage | Where it runs | Result |
|---|---|---|
| Prototype 1: known tone | PC over SCPI, measured on the board | −71 to −77 dB at 1–5 MHz |
| Prototype 2: unknown tone | PC over SCPI, measured on the board | −61 to −70 dB on the first computed anti-wave |
| Prototype 3: random noise 1–5 MHz | PC over SCPI, measured on the board | −46 to −50 dB |
| LMS canceller in Verilog | Simulation and a Vivado build only | −40 to −46 dB, retunes in under 0.2 ms |

Details and plots: [results.md](results.md). The FPGA version has not run on the board yet.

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
| `fpga/awc_lms.v` | Real-time canceller: two weights, delayed filtered-x LMS |
| `fpga/tb_awc_lms.v` | Test bench: the tone changes amplitude, phase and frequency |
| `fpga/plot_sim.py` | Plots the test bench CSV |
| `fpga/rp/awc_sys.v` | Red Pitaya wrapper in place of the PID block, registers at 0x40300000 |
| `fpga/rp/tb_awc_sys.v` | Register and mode test for the wrapper |
| `fpga/rp/make_project.sh` | Creates `prj/awc` in a RedPitaya-FPGA checkout (branch `Release-2026.1`) |
| `fpga/check_timing.tcl` | Vivado build for the Zynq 7010 at 125 MHz, resource and timing reports |
| `results/` | Raw results (`.json`, `.csv`) and plots |

## Usage

Python needs numpy and matplotlib. The scripts refuse more than 0.5 V or 5 MHz and stop before the inputs clip.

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
