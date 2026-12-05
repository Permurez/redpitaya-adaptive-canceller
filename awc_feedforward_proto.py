#!/usr/bin/env python3
"""Prototype 3: feed-forward cancellation of random noise (1-5 MHz).

Wiring:
    OUT1 --+-- wire ------------> IN1   (reference: a tap of the disturbance)
           +-- ~1k --+
    OUT2 ---- ~1k ---+-- N -----> IN2   (here the signal should disappear)
Both input jumpers on LV.

The anti-wave is computed from IN1 only. IN2 is used for the one-time
calibration and to measure the result.

Limit: each random waveform repeats every 131 us while the PC computes.
Noise that never repeats needs a real-time loop (FPGA) and a disturbance
path delayed by at least the loop latency (about 250 ns).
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

BAND = np.arange(132, 656)   # FFT bins of 1-5 MHz
CAL_AMP = 0.3                # V peak during calibration
MIN_LEVEL = 30               # codes rms, below this a wire is probably missing


def spectrum(x):
    return 2 / N * np.fft.rfft(x)[BAND]


def waveform(spec):
    full = np.zeros(N // 2 + 1, complex)
    full[BAND] = spec * N / 2
    return np.fft.irfft(full, N)


def rms(spec):
    return float(np.sqrt(np.sum(np.abs(spec) ** 2) / 2))


class Board(base.RedPitaya):
    def prepare(self):
        self.setup(FS / N)
        self.cfg("ACQ:SOUR2:GAIN LV")
        for ch in (1, 2):
            self.cfg(f"SOUR{ch}:FUNC ARBITRARY")
            self.play(ch, np.zeros(N))

    def play(self, ch, wave):
        """Repeat wave (N samples, volts) on an output, one sample per clock."""
        peak = float(np.max(np.abs(wave)))
        self.cfg(f"SOUR{ch}:VOLT {peak:.6f}")
        if peak > 0:
            self.send(f"SOUR{ch}:TRAC:DATA:DATA " + ",".join(f"{v:.5f}" for v in wave / peak))
            reply = self.query("SYST:ERR?")
            if not reply.startswith("0"):
                raise base.ScpiError(f"SOUR{ch}:TRAC:DATA:DATA: {reply}")
        self.cfg(f"SOUR{ch}:FREQ:FIX {FS / N!r}")   # exact value, no rounding

    def capture_both(self):
        self.send("ACQ:START")
        self.send("ACQ:TRig AWG_PE")
        time.sleep(0.01)
        self.send("SOUR:TRig:INT")
        self._wait("ACQ:TRig:STAT?", "TD")
        self._wait("ACQ:TRig:FILL?", "1")
        data = []
        for ch in (1, 2):
            text = self.query(f"ACQ:SOUR{ch}:DATA?")
            data.append(np.array([float(v) for v in text.strip("{}").split(",")]))
            if data[-1].size != N:
                raise base.ScpiError(f"ACQ:SOUR{ch}:DATA?: got {data[-1].size} samples")
        self.send("ACQ:STOP")
        return data


class Simulator:
    # (output, input): gain, delay in s
    PATHS = {(1, 1): (0.95, 240e-9), (1, 2): (0.50, 250e-9),
             (2, 1): (0.02, 270e-9), (2, 2): (0.45, 262e-9)}

    def __init__(self):
        self.rng = np.random.default_rng()
        self.wave = {1: np.zeros(N), 2: np.zeros(N)}

    def prepare(self):
        pass

    def outputs(self, on):
        pass

    def play(self, ch, wave):
        self.wave[ch] = np.round(wave * FULL_SCALE) / FULL_SCALE   # 14-bit DAC

    def capture_both(self):
        f = np.fft.rfftfreq(N, 1 / FS)
        out = []
        for inp in (1, 2):
            x = self.rng.normal(0, 4, N)
            for ch in (1, 2):
                gain, delay = self.PATHS[ch, inp]
                h = gain / (1 + 1j * f / 20e6) * np.exp(-2j * np.pi * f * delay)
                x += FULL_SCALE * np.fft.irfft(np.fft.rfft(self.wave[ch]) * h, N)
            out.append(np.clip(np.round(x), -FULL_SCALE, FULL_SCALE - 1))
        return out

    def close(self):
        pass


class FeedForward:
    def __init__(self, dev, args):
        self.dev, self.args = dev, args

    def listen(self):
        """Averaged spectra of IN1 and IN2."""
        time.sleep(self.args.settle)
        total = np.zeros((2, BAND.size), complex)
        for _ in range(self.args.avg):
            for i, x in enumerate(self.dev.capture_both()):
                base.check_peak(x)
                total[i] += spectrum(x)
        return total / self.args.avg

    def require(self, spec, text):
        if rms(spec) < MIN_LEVEL:
            raise base.StopMeasurement(f"STOP: {text} ({rms(spec):.1f} codes rms), check the wires")

    def calibrate(self, rng):
        silence = np.zeros(N)
        flat = waveform(np.exp(2j * np.pi * rng.random(BAND.size)))
        flat *= CAL_AMP / np.max(np.abs(flat))

        self.dev.play(1, flat)
        self.dev.play(2, silence)
        in1, in2 = self.listen()
        self.require(in1, "OUT1 not visible on IN1")
        self.require(in2, "OUT1 not visible on IN2")
        self.ref_to_err = in2 / in1

        self.dev.play(1, silence)
        self.dev.play(2, flat)
        _, in2 = self.listen()
        self.require(in2, "OUT2 not visible on IN2")
        self.out2_to_err = in2 / spectrum(flat)

        self.dev.play(2, silence)
        self.floor = rms(self.listen()[1])

    def cancel(self):
        self.dev.play(2, np.zeros(N))
        in1, before = self.listen()
        anti = waveform(-self.ref_to_err * in1 / self.out2_to_err)   # from IN1 only
        peak = np.max(np.abs(anti))
        if peak > MAX_AMP:
            print(f"WARNING: anti-wave needs {peak:.2f} V, limited to {MAX_AMP} V")
            anti *= MAX_AMP / peak
        self.dev.play(2, anti)
        return before, self.listen()[1]


def save(args, floor, rows, before, after):
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"awc_feedforward_{datetime.now():%Y%m%d_%H%M%S}"
    data = {"simulated": args.sim, "params": vars(args), "floor_codes_rms": floor, "trials": rows}
    path.with_suffix(".json").write_text(json.dumps(data, indent=2, ensure_ascii=False))
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("WARNING: matplotlib is missing, no .png written")
        return path
    fig, ax = plt.subplots(figsize=(9, 4.5))
    for spec, name in ((before, "before"), (after, "after")):
        ax.plot(BAND * FS / N / 1e6, 20 * np.log10(np.maximum(np.abs(spec), 1e-3) / FULL_SCALE),
                lw=0.8, label=name)
    ax.set(xlabel="Frequency [MHz]", ylabel="Level [dBFS]", title="IN2 spectrum, last trial")
    ax.grid(alpha=0.4)
    ax.legend()
    fig.tight_layout()
    fig.savefig(path.with_suffix(".png"), dpi=130)
    return path


def parse_args():
    ap = argparse.ArgumentParser(description="Feed-forward cancellation of random noise")
    ap.add_argument("--host", default="192.168.1.11", help="board IP address")
    ap.add_argument("--port", type=int, default=5000, help="SCPI port")
    ap.add_argument("--trials", type=int, default=5, help="number of random signals")
    ap.add_argument("--avg", type=int, default=8, help="captures averaged per measurement")
    ap.add_argument("--settle", type=float, default=0.1, help="wait after output change in s")
    ap.add_argument("--sim", action="store_true", help="run without the board")
    ap.add_argument("--tag", default="", help="free text stored in the result file")
    ap.add_argument("--out-dir", default=".", help="folder for result files")
    a = ap.parse_args()
    if a.trials < 1 or a.avg < 1:
        ap.error("--trials and --avg must be at least 1")
    return a


def main():
    args = parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("terminated"))
    rng = np.random.default_rng()
    rows, dev = [], None
    try:
        dev = Simulator() if args.sim else Board(args.host, args.port)
        dev.prepare()
        dev.outputs(True)
        ff = FeedForward(dev, args)
        print("calibrating ...", flush=True)
        ff.calibrate(rng)

        print("\n  trial  before [codes rms]  after [codes rms]  cancellation [dB]")
        for i in range(args.trials):
            # New random noise: random level and phase in every 7.6 kHz bin.
            noise = waveform(rng.normal(size=BAND.size) + 1j * rng.normal(size=BAND.size))
            dev.play(1, noise * rng.uniform(0.1, 0.3) / np.max(np.abs(noise)))
            before, after = ff.cancel()
            result = 20 * np.log10(rms(after) / rms(before))
            rows.append({"before_codes_rms": rms(before), "after_codes_rms": rms(after),
                         "cancellation_db": float(result)})
            print(f"  {i + 1:5d}  {rms(before):18.1f}  {rms(after):17.2f}  {result:17.1f}", flush=True)
    except base.StopMeasurement as e:
        print(e)
        return 2
    except (OSError, base.ScpiError) as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 1
    finally:
        if dev:
            dev.close()
    print(f"\nmeasurement floor: {ff.floor:.2f} codes rms")
    print(f"saved: {save(args, ff.floor, rows, before, after)}.*" + ("  (SIMULATION)" if args.sim else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
