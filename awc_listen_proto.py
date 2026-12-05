#!/usr/bin/env python3
"""Prototype 2: listen, compute, transmit. Same wiring as awc_wired_proto.py.

1. Calibrate once: how does a tone from OUT2 arrive at IN1 (1-5 MHz)?
2. OUT1 plays a random tone. The algorithm is not told what it is.
3. Listen on IN1 and detect frequency, amplitude and phase.
4. Compute the opposite wave and play it on OUT2, without trial and error.
5. Optionally correct it from the measured residual.

Limits: one tone on the FFT grid (7.6 kHz steps), and OUT1 and OUT2 share one
clock and one trigger. A foreign source would need a real-time loop (FPGA).
"""
import argparse
import json
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

import awc_wired_proto as base
from awc_wired_proto import FS, FULL_SCALE, MAX_AMP, N

K_MIN, K_MAX = 132, 655      # FFT bins of 1-5 MHz
CAL_AMP = 0.3                # V on OUT2 during calibration
WINDOW_DELAY = (base.TRIG_DELAY - N // 2) / FS  # trigger to first sample, s


class Board(base.RedPitaya):
    def set_freq(self, ch, f):
        self.cfg(f"SOUR{ch}:FREQ:FIX {f:.3f}")


class Simulator(base.Simulator):
    """Like the base simulator, with separate tones, delays and a roll-off."""
    GAIN = {1: 0.50, 2: 0.45}
    DELAY = {1: 250e-9, 2: 262e-9}

    def __init__(self):
        super().__init__()
        self.freq = {1: 1e6, 2: 1e6}

    def setup(self, f):
        self.freq = {1: f, 2: f}

    def set_freq(self, ch, f):
        self.freq[ch] = f

    def capture(self, trigger="AWG_PE"):
        t = np.arange(N) / FS + WINDOW_DELAY
        x = self.rng.normal(0, 3, N)
        for ch in (1, 2):
            f = self.freq[ch]
            z = self.src[ch] * self.GAIN[ch] / (1 + 1j * f / 20e6) * self.on
            x += FULL_SCALE * np.imag(z * np.exp(2j * np.pi * f * (t - self.DELAY[ch])))
        return np.clip(np.round(x), -FULL_SCALE, FULL_SCALE - 1)


class Canceller:
    """Knows only the IN1 samples and the OUT2 calibration."""

    def __init__(self, dev, args):
        self.dev, self.args = dev, args

    def spectrum(self):
        """Complex amplitude per FFT bin, averaged over --avg captures."""
        time.sleep(self.args.settle)
        total = 0
        for _ in range(self.args.avg):
            x = self.dev.capture()
            base.check_peak(x)
            total = total + 2 / N * np.fft.rfft(x)
        return total / self.args.avg

    def play(self, k, z):
        """Play the complex amplitude z (V) on OUT2 at bin k."""
        z *= min(1.0, MAX_AMP / max(abs(z), 1e-12))
        self.dev.set_freq(2, k * FS / N)
        self.dev.set_source(2, abs(z), float(np.degrees(np.angle(z))))
        return z

    def calibrate(self):
        ks = np.unique(np.linspace(K_MIN, K_MAX, self.args.cal_points).round().astype(int))
        gains = []
        for k in ks:
            self.play(k, CAL_AMP)
            gains.append(self.spectrum()[k] / CAL_AMP)
        # Does a positive phase setting turn the measured phase the same way?
        self.play(ks[-1], 1j * CAL_AMP)
        turned = self.spectrum()[ks[-1]] / CAL_AMP / gains[-1]
        self.mirrored = turned.imag < 0
        # Remove the known window delay so that the phase is smooth over frequency.
        g = np.array(gains) * np.exp(-2j * np.pi * ks * FS / N * WINDOW_DELAY)
        u = self._unit(ks)
        self.mag = np.polyfit(u, np.abs(g), 4)
        self.phase = np.polyfit(u, np.unwrap(np.angle(g)), 4)
        self.dev.set_source(2, 0, 0)

    @staticmethod
    def _unit(k):
        return (2 * np.asarray(k) - K_MIN - K_MAX) / (K_MAX - K_MIN)

    def gain(self, k):
        u = self._unit(k)
        phase = np.polyval(self.phase, u) + 2 * np.pi * k * FS / N * WINDOW_DELAY
        return np.polyval(self.mag, u) * np.exp(1j * phase)

    def drive(self, y, k):
        """OUT2 setting that produces -y at IN1."""
        z = -y / self.gain(k)
        return z.conjugate() if self.mirrored else z

    def cancel(self):
        self.dev.set_source(2, 0, 0)
        before = self.spectrum()                                    # listen
        k = K_MIN + int(np.argmax(np.abs(before[K_MIN:K_MAX + 1])))  # detect
        y0 = before[k]
        if abs(y0) < 20:
            raise base.StopMeasurement(f"STOP: no signal found ({abs(y0):.1f} codes)")
        z = self.play(k, self.drive(y0, k))                         # compute + transmit
        after = self.spectrum()
        levels = [20 * np.log10(abs(after[k]) / abs(y0))]
        for _ in range(self.args.corrections):
            z = self.play(k, z + self.drive(after[k], k))
            after = self.spectrum()
            levels.append(20 * np.log10(abs(after[k]) / abs(y0)))
        return k, abs(y0), [float(v) for v in levels], before, after


def save(args, rows, before, after):
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"awc_listen_{datetime.now():%Y%m%d_%H%M%S}"
    data = {"simulated": args.sim, "params": vars(args), "trials": rows}
    path.with_suffix(".json").write_text(json.dumps(data, indent=2, ensure_ascii=False))
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("WARNING: matplotlib is missing, no .png written")
        return path
    fig, ax = plt.subplots(figsize=(9, 4.5))
    freqs = np.fft.rfftfreq(N, 1 / FS) / 1e6
    for spec, name in ((before, "before"), (after, "after")):
        ax.plot(freqs, 20 * np.log10(np.maximum(np.abs(spec), 1e-3) / FULL_SCALE),
                lw=0.8, label=name)
    ax.set(xlim=(0, 10), xlabel="Frequency [MHz]", ylabel="Level [dBFS]",
           title="IN1 spectrum, last trial")
    ax.grid(alpha=0.4)
    ax.legend()
    fig.tight_layout()
    fig.savefig(path.with_suffix(".png"), dpi=130)
    return path


def parse_args():
    ap = argparse.ArgumentParser(description="Listen, compute and cancel an unknown tone")
    ap.add_argument("--host", default="192.168.1.11", help="board IP address")
    ap.add_argument("--port", type=int, default=5000, help="SCPI port")
    ap.add_argument("--trials", type=int, default=5, help="number of random tones")
    ap.add_argument("--corrections", type=int, default=2, help="corrections after the first shot")
    ap.add_argument("--cal-points", type=int, default=17, help="calibration frequencies")
    ap.add_argument("--avg", type=int, default=4, help="captures averaged per measurement")
    ap.add_argument("--settle", type=float, default=0.1, help="wait after output change in s")
    ap.add_argument("--sim", action="store_true", help="run without the board")
    ap.add_argument("--tag", default="", help="free text stored in the result file")
    ap.add_argument("--out-dir", default=".", help="folder for result files")
    a = ap.parse_args()
    if a.trials < 1 or a.avg < 1 or a.cal_points < 9 or a.corrections < 0:
        ap.error("--trials and --avg must be at least 1, --cal-points at least 9")
    return a


def main():
    args = parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("terminated"))
    rng = np.random.default_rng()
    rows, dev = [], None
    try:
        dev = Simulator() if args.sim else Board(args.host, args.port)
        dev.setup(K_MIN * FS / N)
        for ch in (1, 2):
            dev.set_source(ch, 0, 0)
        dev.outputs(True)
        canceller = Canceller(dev, args)
        print("calibrating OUT2 -> IN1 ...", flush=True)
        canceller.calibrate()

        print("\n  played [MHz]  detected [MHz]  level [codes]  first shot [dB]  corrected [dB]")
        for _ in range(args.trials):
            # Random disturbance. None of these values reach the canceller.
            k_true = int(rng.integers(K_MIN, K_MAX + 1))
            amp, phase = rng.uniform(0.1, 0.3), rng.uniform(-180, 180)
            dev.set_freq(1, k_true * FS / N)
            dev.set_source(1, amp, phase)

            k, level, dbs, before, after = canceller.cancel()
            rows.append({"played_hz": k_true * FS / N, "played_amp_v": amp,
                         "played_phase_deg": phase, "detected_hz": k * FS / N,
                         "level_codes": float(level), "residual_db": dbs})
            print(f"  {k_true * FS / N / 1e6:12.4f}  {k * FS / N / 1e6:14.4f}  {level:13.0f}"
                  f"  {dbs[0]:15.1f}  {dbs[-1]:14.1f}", flush=True)
    except base.StopMeasurement as e:
        print(e)
        return 2
    except (OSError, base.ScpiError) as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 1
    finally:
        if dev:
            dev.close()
    print(f"\nsaved: {save(args, rows, before, after)}.*"
          + ("  (SIMULATION)" if args.sim else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
