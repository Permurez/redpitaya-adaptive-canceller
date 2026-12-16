#!/usr/bin/env python3
"""Cancel a signal from an external generator with AWC3. OUT1 stays silent.

    generator --+-- wire ---------> IN1        GND of the generator to GND of the board
                +-- 1k --+                     both input jumpers LV
    OUT2 --------- 1k ---+-- N ---> IN2        nothing connected to OUT1

Set the generator to 1-5 MHz, at most 0.3 V peak (0.6 Vpp) without DC offset,
BEFORE connecting it. A generator set for a 50 ohm load gives twice the voltage here.
Usage: awc3_external.py [--seconds 30] [--sim]"""
import argparse
import json
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

import awc3_multitone as m
import awc_sweep
import awc_wired_proto as base
from awc_wired_proto import N, StopMeasurement

MAX_PEAK = 0.36 * 8192     # 0.3 V plus a margin for the gain error and noise
WIN = np.hanning(N)


def levels(dev, n):
    """Peak of IN1 and rms of IN1, IN2 and IN2 in 0.5-6 MHz. Windowed: an external
    tone does not sit on an FFT bin."""
    peak, p = 0, np.zeros(3)
    for _ in range(n):
        a, b = dev.capture_both()
        for x in (a, b):
            base.check_peak(x)
        peak = max(peak, np.abs(a - a.mean()).max())
        s = np.abs(np.fft.rfft((b - b.mean()) * WIN)) ** 2 * 2 / (N * np.sum(WIN ** 2))
        if np.sqrt(2 * 1.5 * m.in_band(s, m.RING_BAND).max()) * np.sqrt(N * np.sum(WIN ** 2)) / np.sum(WIN) > m.RING_LIMIT:
            raise StopMeasurement("STOP: strong line at 18-35 MHz on IN2 (loop oscillation?)")
        p += a.var(), b.var(), m.in_band(s, m.BAND).sum()
    return peak, *np.sqrt(p / n)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--out-dir", default=".")
    a = ap.parse_args()
    a.tap, a.mu_shift = 8, 2
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("terminated"))
    fpga = m.Sim("AWC3") if a.sim else awc_sweep.Fpga("192.168.1.11")
    if m.BLOCKS.get(fpga.read("id") & 0xFFFFFFFF, ("",))[0] != "AWC3":
        sys.exit("STOP: AWC3 is not on the board")
    m.set_reg(fpga, "mode", 0)
    dev = fpga if a.sim else m.Board("192.168.1.11", 5000)
    rows = []
    try:
        dev.prepare(3e6)                       # both generators of the board off
        if a.sim:
            dev.play(m.waveform([1.3, 2.9, 4.6], None), 0.3)
        m.set_up(fpga, a)
        peak, in1, in2, off = levels(dev, 4)
        print(f"generator: IN1 peak {peak / 8192:.2f} V, rms {in1:.0f} codes; IN2 {in2:.0f} codes")
        if peak > MAX_PEAK:
            raise StopMeasurement("STOP: IN1 is above 0.3 V peak, turn the generator down")
        if min(in1, in2) < m.MIN_LEVEL:
            raise StopMeasurement("STOP: no signal on IN1 or IN2, check the generator and the wires")
        m.set_reg(fpga, "mode", 2)
        t0 = time.monotonic()
        while True:
            time.sleep(0 if a.sim else 0.3)
            t = time.monotonic() - t0
            peak, in1, now, band = levels(dev, 1)
            if peak > MAX_PEAK:
                raise StopMeasurement("STOP: IN1 is above 0.3 V peak, turn the generator down")
            rows.append({"t_s": t, "band_db": m.db(band, off), "whole_in2_db": m.db(now, in2), "in1_rms": in1})
            print(f"  {t:4.0f} s  0.5-6 MHz: {rows[-1]['band_db']:6.1f} dB  whole IN2: {rows[-1]['whole_in2_db']:6.1f} dB", flush=True)
            if now > 1.4 * max(in2, 0.5 * in1):
                raise StopMeasurement("STOP: IN2 grew with the canceller on")
            if t >= a.seconds:
                break
    except StopMeasurement as e:
        print(e)
        return 2
    finally:
        try:
            fpga.write("mode", 0)
        finally:
            dev.close()
        if rows:
            out = Path(a.out_dir) / f"awc3_external_{'sim_' if a.sim else ''}{datetime.now():%Y%m%d_%H%M%S}.json"
            out.write_text(json.dumps({"simulated": a.sim, "rows": rows}, indent=1))
            print(f"saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
