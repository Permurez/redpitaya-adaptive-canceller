#!/usr/bin/env python3
"""Distorted waves and noise of growing width, on AWC3. Wiring and limits as in
awc3_multitone.py. Everything stays in 1-5 MHz: the waves have a 1 MHz
fundamental and are cut after the 5th harmonic.
The noise repeats every 131 us; the filter remembers about 1 us.
Noise of 2 MHz and more needs weights so large that the OUT2 -> IN1 leakage loop has
no margin left (gain 1.0 at 2 MHz, 1.8 at 4 MHz), so the default stops at 1 MHz.
Usage: awc3_shapes.py [--max-width MHZ] [--sim] [--out-dir DIR]"""
import argparse
import json
import signal
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

import awc3_multitone as m
import awc_sweep
from awc_wired_proto import N, StopMeasurement

F1 = m.tone_bin(1.0)
WIDTHS = [0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 4.0]      # MHz, centred at 3 MHz


def harmonics(amps):
    x = sum(a * np.sin(2 * np.pi * F1 * h * np.arange(N) / N) for h, a in amps.items())
    return x / np.abs(x).max()


SIGNALS = {
    "square (1, 3, 5 MHz)": ("shape", harmonics({h: 1 / h for h in (1, 3, 5)})),
    "sawtooth (1 to 5 MHz)": ("shape", harmonics({h: 1 / h for h in range(1, 6)})),
    "pulses (1 to 5 MHz, equal)": ("shape", harmonics({h: 1 for h in range(1, 6)})),
    **{f"noise {w:g} MHz wide": (w, m.waveform([], (3.0, w / 2))) for w in WIDTHS},
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--max-width", type=float, default=1.0, help="widest noise in MHz")
    ap.add_argument("--out-dir", default=".")
    a = ap.parse_args()
    a.tap, a.mu_shift, a.avg, a.settle = 8, 2, 1 if a.sim else 4, 0.3
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("terminated"))
    fpga = m.Sim("AWC3") if a.sim else awc_sweep.Fpga("192.168.1.11")
    if m.BLOCKS.get(fpga.read("id") & 0xFFFFFFFF, ("",))[0] != "AWC3":
        sys.exit("STOP: AWC3 is not on the board")
    m.set_reg(fpga, "mode", 0)
    dev = fpga if a.sim else m.Board("192.168.1.11", 5000)
    rows = []
    try:
        dev.prepare(3e6)
        m.set_up(fpga, a)
        for name, (kind, wave) in SIGNALS.items():
            if kind != "shape" and kind > a.max_width:
                continue
            m.set_reg(fpga, "mode", 0)
            dev.play(wave, m.OUT1_PEAK)
            off = m.measure(dev, a)
            if min(m.rms(off[0]), m.rms(off[1])) < m.MIN_LEVEL:
                raise StopMeasurement("STOP: no signal on IN1 or IN2, check the wires")
            m.set_reg(fpga, "mode", 2)
            on = m.measure(dev, a)
            w = m.read_weights(fpga, "AWC3")
            band = m.db(m.rms(m.in_band(on[1], m.BAND)), m.rms(m.in_band(off[1], m.BAND)))
            whole = m.db(m.rms(on[1]), m.rms(off[1]))
            rows.append({"signal": name, "kind": kind, "band_db": band, "whole_in2_db": whole,
                         "off_rms": m.rms(off[1]), "weights": w})
            print(f"  {name:28s} 0.5-6 MHz: {band:6.1f} dB  whole IN2: {whole:6.1f} dB  sum|w| {np.abs(w).sum():.2f}", flush=True)
            if whole > 3:
                raise StopMeasurement("STOP: IN2 grew with the canceller on")
            if np.abs(w).max() > 5:
                raise StopMeasurement("STOP: a weight is above 5")
        m.set_reg(fpga, "mode", 0)
    except StopMeasurement as e:
        print(e)
        return 2
    finally:
        try:
            fpga.write("mode", 0)
        finally:
            dev.close()
        if rows:
            out = Path(a.out_dir) / f"awc3_shapes_{'sim_' if a.sim else ''}{datetime.now():%Y%m%d_%H%M%S}.json"
            out.write_text(json.dumps({"simulated": a.sim, "tap": a.tap, "mu_shift": a.mu_shift, "rows": rows}, indent=1))
            print(f"saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
