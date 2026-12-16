#!/usr/bin/env python3
"""Signals that change, on AWC3. Wiring and limits as in awc3_multitone.py.
Part 1: the mixture is swapped while the canceller stays on and keeps its weights.
Part 2: tones whose frequency or strength changes all the time. The pattern fills
the 131 us buffer of OUT1 and then repeats.
Usage: awc3_changing.py [--sim] [--out-dir DIR]"""
import argparse
import json
import signal
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

import awc3_multitone as m
import awc_sweep
from awc_wired_proto import FS, N, StopMeasurement

SWAPS = ["one", "two", "three", "five", "close", "one"]
T = np.arange(N) / N


def wobble(tones, dev_mhz, turns, am=0.0):
    """Tones that swing by +-dev_mhz and by a fraction am in strength, `turns` times per buffer."""
    x = np.zeros(N)
    for i, f in enumerate(tones):
        dphi = dev_mhz * 1e6 * N / FS / turns * np.sin(2 * np.pi * turns * T + i)
        x += (1 + am * np.sin(2 * np.pi * turns * T + 2 * i)) * np.sin(2 * np.pi * m.tone_bin(f) * T + dphi + i)
    return x / np.abs(x).max()


THREE = [1.5, 2.9, 4.4]
CHANGING = {
    "3 tones, strength +-50 %, 7.6 kHz": wobble(THREE, 0, 1, 0.5),
    "3 tones, +-20 kHz, 7.6 kHz": wobble(THREE, 0.02, 1),
    "3 tones, +-100 kHz, 7.6 kHz": wobble(THREE, 0.1, 1),
    "3 tones, +-300 kHz, 7.6 kHz": wobble(THREE, 0.3, 1),
    "3 tones, +-100 kHz, 31 kHz, +-50 %": wobble(THREE, 0.1, 4, 0.5),
}


def level(s):
    return m.rms(m.in_band(s[1], m.BAND)), m.rms(s[1])


def report(name, off, on, rows, part):
    if min(m.rms(off[0]), m.rms(off[1])) < m.MIN_LEVEL:
        raise StopMeasurement("STOP: no signal on IN1 or IN2, check the wires")
    band, whole = (m.db(a, b) for a, b in zip(level(on), level(off)))
    rows.append({"part": part, "signal": name, "band_db": band, "whole_in2_db": whole, "off_rms": m.rms(off[1])})
    print(f"  {name:36s} 0.5-6 MHz: {band:6.1f} dB  whole IN2: {whole:6.1f} dB", flush=True)
    if whole > 3:
        raise StopMeasurement("STOP: IN2 grew with the canceller on")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--out-dir", default=".")
    a = ap.parse_args()
    a.tap, a.mu_shift, a.avg, a.settle = 8, 2, 1 if a.sim else 4, 0.3
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("terminated"))
    fpga = m.Sim("AWC3") if a.sim else awc_sweep.Fpga("192.168.1.11")
    if m.BLOCKS.get(fpga.read("id") & 0xFFFFFFFF, ("",))[0] != "AWC3":
        sys.exit("STOP: AWC3 is not on the board")
    dev = fpga if a.sim else m.Board("192.168.1.11", 5000)
    rows = []
    try:
        dev.prepare(3e6)
        m.set_up(fpga, a)
        offs = {}
        for name in dict.fromkeys(SWAPS):
            dev.play(m.waveform(*m.CASES[name]), m.OUT1_PEAK)
            offs[name] = m.measure(dev, a)
        print("\ncanceller stays on, the mixture is swapped:")
        m.set_reg(fpga, "mode", 2)
        for name in SWAPS:
            dev.play(m.waveform(*m.CASES[name]), m.OUT1_PEAK)
            report(name, offs[name], m.measure(dev, a), rows, "swap")
        print("\ntones that change all the time:")
        for name, wave in CHANGING.items():
            m.set_reg(fpga, "mode", 0)
            dev.play(wave, m.OUT1_PEAK)
            off = m.measure(dev, a)
            m.set_reg(fpga, "mode", 2)
            report(name, off, m.measure(dev, a), rows, "changing")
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
            out = Path(a.out_dir) / f"awc3_changing_{'sim_' if a.sim else ''}{datetime.now():%Y%m%d_%H%M%S}.json"
            out.write_text(json.dumps({"simulated": a.sim, "tap": a.tap, "mu_shift": a.mu_shift, "rows": rows}, indent=1))
            print(f"saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
