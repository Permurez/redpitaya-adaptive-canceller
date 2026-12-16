#!/usr/bin/env python3
"""Several tones and narrow-band noise at once, on the FPGA cancellers AWC2 and AWC3.

Wiring (same as awc_fpga_test.py, both input jumpers LV):
    OUT1 --+-- wire ------------> IN1   (reference)
           +-- 1k ---+
    OUT2 ---- 1k ----+-- N -----> IN2   (residual)

Usage:
    python3 awc3_multitone.py load FILE.bin
    python3 awc3_multitone.py run [--cases two,three] [--tap N] [--mu-shift N]
    python3 awc3_multitone.py hold --cases three --seconds 300
    python3 awc3_multitone.py run --sim

hold leaves the canceller on and measures every 20 s: with more weights than the
tones need, the spare ones could drift.

OUT1 plays a 16384-sample buffer, 0.3 V peak, content 1-5 MHz. The buffer repeats
every 131 us; the canceller remembers at most a few us, so it cannot use that.
The script finds out which block is loaded (2 weights or 16) and tests that one.
Any STOP, error or Ctrl+C ends with the canceller off and both outputs off.
"""
import argparse
import json
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

import awc_fpga_test as fpga_test
import awc_sweep
import awc_wired_proto as base
from awc_wired_proto import FS, FULL_SCALE, N, ScpiError, StopMeasurement

BLOCKS = {0x41574332: ("AWC2", 2), 0x41574333: ("AWC3", 16)}
DEFAULTS = {"AWC2": dict(tap=10, mu_shift=2), "AWC3": dict(tap=8, mu_shift=2)}
OUT1_PEAK = 0.3           # V, CLAUDE.md limit
S_DELAY = 19              # measured 2026-12-09 and 2026-12-10
MIN_LEVEL = 50            # codes rms, below this a wire is probably missing
RING_BAND = (18e6, 35e6)  # the leakage resonance is near 24 MHz
RING_LIMIT = 50           # codes, STOP when a line this big appears there
BAND = (0.5e6, 6e6)
FREQ = np.fft.rfftfreq(N, 1 / FS)

# name: (tones in MHz, narrow-band noise centre and half width in MHz or None)
CASES = {
    "one": ([3.0], None),
    "two": ([2.0, 5.0], None),
    "two_b": ([1.3, 3.7], None),
    "three": ([1.3, 2.9, 4.6], None),
    "five": ([1.0, 1.9, 2.8, 3.7, 4.6], None),
    "close": ([3.0, 3.5], None),
    "noise": ([], (3.0, 0.05)),
    "noise_tones": ([1.2, 4.7], (3.0, 0.05)),
}

fpga_test.REG.update(tap=0x1C, dc_en=0x20, filt_m1=0x24, w_idx=0x28)


def tone_bin(mhz):
    return int(round(mhz * 1e6 * N / FS))


def waveform(tones, noise, seed=7):
    """One buffer, peak 1. The noise has the power of one tone."""
    rng = np.random.default_rng(seed)
    n = np.arange(N)
    x = np.zeros(N)
    for i, f in enumerate(tones):
        x += np.sin(2 * np.pi * tone_bin(f) * n / N + i)
    if noise:
        lo, hi = tone_bin(noise[0] - noise[1]), tone_bin(noise[0] + noise[1])
        spec = np.zeros(N // 2 + 1, complex)
        spec[lo:hi + 1] = rng.normal(size=hi - lo + 1) + 1j * rng.normal(size=hi - lo + 1)
        y = np.fft.irfft(spec, N)
        x += y / y.std() / np.sqrt(2)
    return x / np.abs(x).max()


class Board(awc_sweep.Board):
    def play(self, wave, volts):
        self.cfg("OUTPUT1:STATE OFF")
        self.cfg("SOUR1:FUNC ARBITRARY")
        self.cfg(f"SOUR1:VOLT {volts:.6f}")
        self.cfg("SOUR1:TRAC:DATA:DATA " + ",".join(f"{v:.5f}" for v in wave))
        self.cfg(f"SOUR1:FREQ:FIX {FS / N!r}")    # one sample per clock
        self.cfg("OUTPUT1:STATE ON")
        self.cfg("SOUR1:TRig:INT")


class Sim:
    """Floating-point model: paths as measured at 1-5 MHz, noise, no offsets."""
    LAT, G1, G2 = 16, 0.508, 0.55

    def __init__(self, block):
        self.n_w = dict(BLOCKS.values())[block]
        self.id = {v[0]: k for k, v in BLOCKS.items()}[block]
        self.regs = {"mode": 0, "s_delay": 19, **DEFAULTS[block], "filt_en": 1, "dc_en": 1, "filt_m1": 1}
        self.rng = np.random.default_rng(1)

    def read(self, name):
        return self.id if name == "id" else self.regs[name]

    def write(self, name, value):
        self.regs[name] = value

    def prepare(self, f):
        pass

    def play(self, wave, volts):
        self.wave = wave * volts * FULL_SCALE
        self.w = np.zeros(self.n_w)

    def capture_both(self):
        pre = 80000 if self.regs["mode"] == 2 and not self.w.any() else 0
        total = pre + N
        d = np.tile(self.wave, total // N + 2)
        x = np.round(d[:total] + self.rng.normal(0, 5, total))
        e = np.round(self.G1 * d[:total] + self.rng.normal(0, 5, total))
        if self.regs["mode"] != 2:
            return [x, e]
        lags = np.arange(self.n_w) * self.regs["tap"]
        pad = 200
        xp = np.concatenate([x[-pad - (total % N):][:pad] * 0, x])
        mu = 2.0 ** -(28 + self.regs["mu_shift"])
        o = np.zeros(total + pad)
        for i in range(total):
            j = i + pad
            e[i] += self.G2 * o[j - self.LAT]
            o[j] = np.clip(self.w @ xp[np.maximum(j - lags - 5, 0)], -4096, 4096)
            self.w = self.w - mu * e[i] * xp[np.maximum(j - lags - 5 - self.LAT, 0)]
        return [x[pre:], e[pre:]]

    def close(self):
        self.write("mode", 0)


def spectrum(x):
    """Line amplitudes in codes. Everything on OUT1 sits exactly on a bin."""
    return 2 / N * np.abs(np.fft.rfft(x - x.mean()))


def in_band(s, band):
    m = (FREQ >= band[0]) & (FREQ <= band[1])
    return s[m]


def measure(dev, args):
    """Power-averaged spectra of IN1 and IN2."""
    time.sleep(0 if args.sim else args.settle)
    p = np.zeros((2, N // 2 + 1))
    for _ in range(args.avg):
        for i, x in enumerate(dev.capture_both()):
            base.check_peak(x)
            p[i] += spectrum(x) ** 2
    s = np.sqrt(p / args.avg)
    ring = in_band(s[1], RING_BAND).max()
    if ring > RING_LIMIT:
        raise StopMeasurement(f"STOP: {ring:.0f}-code line at 18-35 MHz on IN2 (loop oscillation?)")
    return s


def rms(s):
    return float(np.sqrt(np.sum(s ** 2) / 2))


def db(a, b):
    return float(20 * np.log10(max(a, 1e-3) / b))


def set_reg(fpga, name, value):
    fpga.write(name, value)
    if fpga.read(name) != value:
        raise ScpiError(f"register {name} did not take {value}")


def read_weights(fpga, block):
    """Current weights. AWC2 has w0 and w1, AWC3 shows the one picked by w_idx."""
    if isinstance(fpga, Sim):
        return [float(v) for v in fpga.w]
    if block == "AWC2":
        return [fpga.read(n) / 16384 for n in ("w0", "w1")]
    out = []
    for i in range(16):
        fpga.write("w_idx", i)
        out.append(fpga.read("w0") / 16384)
    return out


def hold(dev, fpga, args, block):
    """Canceller on for --seconds, residual and weights every 20 s."""
    name = args.case_list[0]
    set_up(fpga, args)
    dev.play(waveform(*CASES[name]), args.amp)
    off = measure(dev, args)
    if min(rms(off[0]), rms(off[1])) < MIN_LEVEL:
        raise StopMeasurement("STOP: no signal on IN1 or IN2, check the wires")
    set_reg(fpga, "mode", 2)
    print(f"\n{block}: {name}, tap {args.tap}, mu_shift {args.mu_shift}, {args.seconds:g} s")
    rows, t0 = [], time.monotonic()
    while True:
        t = time.monotonic() - t0
        on = measure(dev, args)
        w = read_weights(fpga, block)
        band = db(rms(in_band(on[1], BAND)), rms(in_band(off[1], BAND)))
        whole = db(rms(on[1]), rms(off[1]))
        rows.append({"t_s": t, "band_db": band, "whole_in2_db": whole, "weights": w})
        print(f"  {t:5.0f} s  0.5-6 MHz: {band:6.1f} dB  whole IN2: {whole:6.1f} dB  sum|w| {np.abs(w).sum():.2f}", flush=True)
        if whole > 3:
            raise StopMeasurement("STOP: IN2 grew with the canceller on")
        if np.abs(w).max() > 5:
            raise StopMeasurement("STOP: a weight is above 5, the weights are running away")
        if t >= args.seconds:
            break
        time.sleep(0 if args.sim else min(20, max(0.1, args.seconds - t)))
    set_reg(fpga, "mode", 0)
    return [{"case": name, "hold": rows}]


def set_up(fpga, args):
    set_reg(fpga, "mode", 0)
    for name, value in (("s_delay", S_DELAY), ("filt_en", 1), ("dc_en", 1),
                        ("tap", args.tap), ("mu_shift", args.mu_shift)):
        set_reg(fpga, name, value)


def run(dev, fpga, args, block):
    set_up(fpga, args)
    print(f"\n{block}: tap {args.tap}, mu_shift {args.mu_shift}, OUT1 {args.amp} V peak")
    rows = []
    for name in args.case_list:
        tones, noise = CASES[name]
        set_reg(fpga, "mode", 0)
        dev.play(waveform(tones, noise), args.amp)
        off = measure(dev, args)
        if min(rms(off[0]), rms(off[1])) < MIN_LEVEL:
            raise StopMeasurement(f"STOP: only {rms(off[0]):.0f} / {rms(off[1]):.0f} codes rms on IN1 / IN2, check the wires")
        set_reg(fpga, "mode", 2)
        on = measure(dev, args)
        weights = read_weights(fpga, block)
        set_reg(fpga, "mode", 0)
        band = db(rms(in_band(on[1], BAND)), rms(in_band(off[1], BAND)))
        whole = db(rms(on[1]), rms(off[1]))
        per_tone = [db(on[1][tone_bin(f)], off[1][tone_bin(f)]) for f in tones]
        rows.append({"case": name, "tones_mhz": tones, "noise_mhz": noise, "tone_db": per_tone,
                     "band_db": band, "whole_in2_db": whole, "off_rms": rms(off[1]), "on_rms": rms(on[1]), "weights": weights,
                     "off": off[1].tolist(), "on": on[1].tolist()})
        what = " + ".join([f"{f:g}" for f in tones] + ([f"noise {noise[0]:g}+-{noise[1]:g}"] if noise else []))
        print(f"  {name:12s} {what:26s} MHz  tones [dB]: {' '.join(f'{v:6.1f}' for v in per_tone) or '-':21s}"
              f"  0.5-6 MHz: {band:6.1f} dB  whole IN2: {whole:6.1f} dB", flush=True)
        if whole > 3:
            raise StopMeasurement("STOP: IN2 grew with the canceller on")
        if args.need is not None and not max(per_tone, default=band) <= args.need:
            raise StopMeasurement(f"STOP: expected {args.need:g} dB or better")
    return rows


def save(args, block, rows):
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"awc3_multitone_{block}_{datetime.now():%Y%m%d_%H%M%S}"
    path.with_suffix(".json").write_text(json.dumps(
        {"simulated": args.sim, "block": block, "params": vars(args), "rows": rows}))
    if args.step == "hold":
        return path
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(len(rows), 1, figsize=(9, 2.3 * len(rows)), sharex=True, squeeze=False)
    m = FREQ <= 8e6
    for ax, r in zip(axes[:, 0], rows):
        for key, color in (("off", "#c44e52"), ("on", "#2a6fbb")):
            level = 20 * np.log10(np.maximum(np.array(r[key])[m], 1e-2) / FULL_SCALE)
            ax.plot(FREQ[m] / 1e6, level, lw=0.9, color=color, label=f"canceller {key}")
        ax.set(ylabel="IN2 [dBFS]", title=f"{r['case']}: {r['band_db']:.1f} dB in 0.5-6 MHz")
        ax.grid(alpha=0.3)
    axes[0, 0].legend(loc="upper right")
    axes[-1, 0].set_xlabel("Frequency [MHz]")
    fig.suptitle(f"{block}, {'SIMULATION' if args.sim else 'measured on the board'}")
    fig.tight_layout(rect=(0, 0, 1, 0.985))
    fig.savefig(path.with_suffix(".png"), dpi=130)
    return path


def parse_args():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["load", "run", "hold"])
    ap.add_argument("bit", nargs="?", help="bitstream for load")
    ap.add_argument("--cases", default=",".join(CASES), help="comma separated: " + ", ".join(CASES))
    ap.add_argument("--amp", type=float, default=OUT1_PEAK, help="peak of OUT1 in V, at most 0.3")
    ap.add_argument("--tap", type=int, help="samples between weights (default 10 on AWC2, 8 on AWC3)")
    ap.add_argument("--mu-shift", type=int, help="larger = slower (default 2)")
    ap.add_argument("--need", type=float, help="STOP if a tone is cancelled less than this, in dB (e.g. -60)")
    ap.add_argument("--seconds", type=float, default=300, help="length of hold")
    ap.add_argument("--avg", type=int, default=4, help="captures averaged per measurement")
    ap.add_argument("--settle", type=float, default=0.3, help="wait after a change in s")
    ap.add_argument("--host", default="192.168.1.11")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--sim", action="store_true", help="run without the board")
    ap.add_argument("--sim-block", choices=list(DEFAULTS), default="AWC3")
    ap.add_argument("--out-dir", default=".")
    a = ap.parse_args()
    a.case_list = a.cases.split(",")
    if set(a.case_list) - set(CASES):
        ap.error(f"unknown case, choose from {', '.join(CASES)}")
    if not 0 < a.amp <= OUT1_PEAK:
        ap.error(f"--amp must be above 0 and at most {OUT1_PEAK} V")
    if a.avg < 1 or (a.tap is not None and not 2 <= a.tap <= 32) or \
            (a.mu_shift is not None and not 0 <= a.mu_shift <= 11):
        ap.error("--avg >= 1, --tap 2-32, --mu-shift 0-11")
    if a.step == "load" and not a.bit:
        ap.error("load needs a file")
    return a


def main():
    args = parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("terminated"))
    fpga = Sim(args.sim_block) if args.sim else awc_sweep.Fpga(args.host)
    dev = None
    try:
        if args.step == "load":
            if args.sim:
                print("--sim: nothing to load")
                return 0
            print(f"loaded {args.bit}, md5 on board {fpga.load(args.bit)}")
        found = fpga.read("id") & 0xFFFFFFFF
        if found not in BLOCKS:
            print(f"STOP: no AWC2 or AWC3 block on the board (ID {found:#x}), load a bitstream first")
            return 2
        block, n_weights = BLOCKS[found]
        print(f"block on the board: {block}, {n_weights} weights, mode {fpga.read('mode')}")
        if args.step == "load":
            return 0
        args.tap = args.tap or DEFAULTS[block]["tap"]
        if args.mu_shift is None:
            args.mu_shift = DEFAULTS[block]["mu_shift"]
        dev = fpga if args.sim else Board(args.host, args.port)
        dev.prepare(3e6)
        rows = (hold if args.step == "hold" else run)(dev, fpga, args, block)
    except StopMeasurement as e:
        print(e)
        return 2
    except (OSError, subprocess.SubprocessError, ScpiError) as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 1
    finally:
        if dev:
            try:
                fpga.write("mode", 0)
            except Exception as e:
                print(f"WARNING: could not switch the canceller off: {e}")
            dev.close()
    print(f"saved: {save(args, block, rows)}.json/.png" + ("  (SIMULATION)" if args.sim else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
