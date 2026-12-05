#!/usr/bin/env python3
"""Single-tone active wave cancellation over wires, Red Pitaya STEMlab 125-14.

Wiring: OUT1 -> ~1k -> N, OUT2 -> ~1k -> N, N -> IN1 (jumper LV).
OUT1 plays the disturbance, OUT2 the anti-wave. Linear model with a complex
OUT2 weight w:  Y(w) = Y0 + w*G,  best weight  w* = -Y0/G.

SCPI syntax: redpitaya.readthedocs.io command list. SYST:ERR? is not listed
there, but it is registered in scpi-server/src/scpi-commands.cpp.
"""
import argparse
import json
import signal
import socket
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

FS = 125e6          # ADC sample rate at decimation 1
N = 16384           # samples per capture
FULL_SCALE = 8192   # ADC codes at 1 V (LV jumper)
PEAK_LIMIT = 8100   # abort at or above this code
MAX_AMP = 0.5       # V, limit for both outputs
MAX_FREQ = 5e6      # Hz
TRIG_DELAY = 8192 + 2048  # window starts 2048 samples after the trigger,
                          # so the generator restart is not in the data


class ScpiError(RuntimeError):
    pass


class StopMeasurement(RuntimeError):
    pass


class RedPitaya:
    def __init__(self, host, port):
        self.addr = (host, port)
        self.connect()

    def connect(self):
        self.sock = socket.create_connection(self.addr, timeout=5)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.buf = b""

    def send(self, cmd):
        self.sock.sendall(cmd.encode("ascii") + b"\r\n")

    def query(self, cmd):
        self.send(cmd)
        while b"\r\n" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ScpiError(f"{cmd}: connection closed by the board")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\r\n", 1)
        return line.decode("ascii", errors="replace").strip()

    def cfg(self, cmd):
        """Send a command and make sure the board accepted it."""
        self.send(cmd)
        reply = self.query("SYST:ERR?")
        if not reply.startswith("0"):
            raise ScpiError(f"{cmd}: {reply}")

    @staticmethod
    def setup_commands(f):
        cmds = ["GEN:RST", "ACQ:RST"]
        for ch in (1, 2):
            cmds += [f"SOUR{ch}:FUNC SINE", f"SOUR{ch}:FREQ:FIX {f:.3f}",
                     f"SOUR{ch}:VOLT:OFFS 0"]
        return cmds + ["ACQ:DEC 1", "ACQ:SOUR1:GAIN LV", "ACQ:DATA:FORMAT ASCII",
                       "ACQ:DATA:UNITS RAW", f"ACQ:TRig:DLY {TRIG_DELAY}"]

    @staticmethod
    def source_commands(ch, amp, phase):
        return [f"SOUR{ch}:VOLT {amp:.6f}", f"SOUR{ch}:PHAS {phase:.4f}"]

    def setup(self, f):
        for cmd in self.setup_commands(f):
            self.cfg(cmd)

    def set_source(self, ch, amp, phase):
        for cmd in self.source_commands(ch, amp, phase):
            self.cfg(cmd)

    def outputs(self, on):
        for ch in (1, 2):
            self.cfg(f"OUTPUT{ch}:STATE {'ON' if on else 'OFF'}")

    def _wait(self, query, wanted):
        t0 = time.monotonic()
        while not self.query(query).upper().startswith(wanted):
            if time.monotonic() - t0 > 5:
                raise TimeoutError(f"{query} did not return {wanted} within 5 s")

    def capture(self, trigger="AWG_PE", checked=False):
        put = self.cfg if checked else self.send
        put("ACQ:START")
        put(f"ACQ:TRig {trigger}")
        if trigger == "AWG_PE":
            time.sleep(0.01)
            put("SOUR:TRig:INT")   # restarts both outputs and fires the trigger
        self._wait("ACQ:TRig:STAT?", "TD")
        self._wait("ACQ:TRig:FILL?", "1")
        text = self.query("ACQ:SOUR1:DATA?")
        self.send("ACQ:STOP")
        x = np.array([float(v) for v in text.strip("{}").split(",")])
        if x.size != N:
            raise ScpiError(f"ACQ:SOUR1:DATA?: expected {N} samples, got {x.size}")
        return x

    def close(self):
        """Switch both outputs off, reconnecting if the link is broken."""
        try:
            self.outputs(False)
        except Exception:
            self.sock.close()
            self.connect()
            self.send("OUTPUT1:STATE OFF")
            self.send("OUTPUT2:STATE OFF")
            self.query("*IDN?")   # make sure both commands were processed
        finally:
            self.sock.close()


class Simulator:
    """Two unknown complex paths, ADC noise and 14-bit quantisation."""
    PATHS = {1: 0.50 * np.exp(1j * np.radians(-40)),
             2: 0.45 * np.exp(1j * np.radians(-12))}

    def __init__(self):
        self.rng = np.random.default_rng()
        self.src = {1: 0j, 2: 0j}
        self.on = False

    def setup(self, f):
        self.w = 2 * np.pi * f / FS

    def set_source(self, ch, amp, phase):
        self.src[ch] = amp * np.exp(1j * np.radians(phase))

    def outputs(self, on):
        self.on = on

    def capture(self, trigger="AWG_PE"):
        z = sum(self.src[c] * self.PATHS[c] for c in (1, 2)) if self.on else 0
        x = FULL_SCALE * np.imag(z * np.exp(1j * self.w * np.arange(N)))
        x = np.round(x + self.rng.normal(0, 3, N))
        return np.clip(x, -FULL_SCALE, FULL_SCALE - 1)

    def close(self):
        self.on = False


def db(power, ref):
    return float(10 * np.log10(max(power, 1e-12) / max(ref, 1e-12)))


def check_peak(x):
    peak = int(np.max(np.abs(x)))
    if peak >= PEAK_LIMIT:
        raise StopMeasurement(f"STOP: peak {peak} codes (limit {PEAK_LIMIT})")
    return peak


class Experiment:
    def __init__(self, dev, args, k, f):
        self.dev, self.args, self.k, self.f = dev, args, k, f
        self.osc = np.exp(-2j * np.pi * k * np.arange(N) / N)
        self.last = None

    def tone(self, x):
        return 2 / N * np.dot(x, self.osc)

    def measure(self, trigger="AWG_PE"):
        """Return (mean complex tone, mean tone power) over --avg captures."""
        ys = []
        for _ in range(self.args.avg):
            self.last = self.dev.capture(trigger)
            check_peak(self.last)
            ys.append(self.tone(self.last))
        ys = np.array(ys)
        return complex(ys.mean()), float(np.mean(np.abs(ys) ** 2))

    def limit(self, w):
        return w * min(1.0, MAX_AMP / max(abs(w) * self.args.amp, 1e-12))

    def at(self, w):
        """Set the OUT2 weight, wait, measure."""
        self.dev.set_source(2, abs(w) * self.args.amp, float(np.degrees(np.angle(w))))
        time.sleep(self.args.settle)
        return self.measure()

    def refine(self, w, y, p, history, label):
        """Iterate w <- w - 0.7*Y/G, keeping only steps that improve."""
        step = 0.7
        for i in range(self.args.iters):
            delta = y / self.G
            if self.mirrored:
                delta = delta.conjugate()
            cand = self.limit(w - step * delta)
            yc, pc = self.at(cand)
            better = pc < p
            history.append((f"{label} {i + 1}", db(pc, self.P0)))
            print(f"  {label} {i + 1}: {db(pc, self.P0):7.1f} dB"
                  f"  {'accepted' if better else 'rejected'}")
            if better:
                w, y, p = cand, yc, pc
            else:
                step /= 2
        return w, p

    def run(self):
        a, dev = self.args, self.dev
        res, hist = {}, []
        dev.setup(self.f)
        dev.set_source(1, a.amp, 0)
        dev.set_source(2, 0, 0)

        dev.outputs(False)
        time.sleep(a.settle)
        _, p_floor = self.measure("NOW")

        dev.outputs(True)
        y0, self.P0 = self.at(0)
        spec_before = self.last
        res["disturbance_codes"] = float(np.sqrt(self.P0))
        res["floor_db"] = db(p_floor, self.P0)
        if res["disturbance_codes"] < 100:
            print("WARNING: disturbance only < 100 codes")
        if res["floor_db"] > -20:
            print("WARNING: Disturbance barely visible above the floor")

        # Four-point power method: needs no stable capture phase.
        y1, p1 = self.at(1)
        _, pm = self.at(-1)
        yj, pj = self.at(1j)
        res["naive_db"] = db(pm, self.P0)
        hist.append(("naive", res["naive_db"]))
        g = (p1 + pm) / 2 - self.P0
        cr = (p1 - pm) / 4
        ci = (self.P0 + g - pj) / 2
        if g <= 0:
            raise StopMeasurement("STOP: OUT2 has no visible effect on IN1")
        w = self.limit((-cr + 1j * ci) / g)
        y, p = self.at(w)
        res["four_point_db"] = db(p, self.P0)
        hist.append(("4-point", res["four_point_db"]))
        print(f"  4-point: {res['four_point_db']:7.1f} dB")

        # Complex refinement. "mirrored" covers an opposite phase sign of OUT2.
        self.G = y1 - y0
        self.mirrored = abs(yj - y0 + 1j * self.G) < abs(yj - y0 - 1j * self.G)
        w, p = self.refine(w, y, p, hist, "refine")

        _, p = self.at(w)   # fresh reading, not the luckiest one
        spec_after = self.last
        res["adaptive_db"] = db(p, self.P0)
        hist.append(("final", res["adaptive_db"]))
        res["w_abs"], res["w_phase_deg"] = abs(w), float(np.degrees(np.angle(w)))

        if a.hold > 0:
            res["hold"] = []
            t0 = time.monotonic()
            t_next = min(a.hold_step, a.hold)
            while True:
                time.sleep(max(0, t0 + t_next - time.monotonic()))
                _, p = self.measure()
                res["hold"].append((round(t_next, 1), db(p, self.P0)))
                print(f"  hold {t_next:5.0f} s: {res['hold'][-1][1]:7.1f} dB", flush=True)
                if t_next >= a.hold:
                    break
                t_next = min(t_next + a.hold_step, a.hold)

        # Control: with OUT2 at zero the disturbance must come back (~0 dB).
        _, p = self.at(0)
        res["control_out2_zero_db"] = db(p, self.P0)

        if a.track:
            # Disturbance change: rotate OUT1 by 30 deg, then adapt again.
            dev.set_source(1, a.amp, 30)
            y, p = self.at(w)
            res["track_frozen_db"] = db(p, self.P0)
            w2, _ = self.refine(w, y, p, [], "track")
            _, p = self.at(w2)
            res["track_readapted_db"] = db(p, self.P0)
        return res, hist, spec_before, spec_after


def save(args, f, k, res, hist, before, after):
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    base = out / f"awc_proto_{datetime.now():%Y%m%d_%H%M%S}"
    data = {"simulated": args.sim, "tag": args.tag,
            "host": None if args.sim else args.host, "freq_hz": f, "bin": k,
            "params": vars(args), "results": res, "history": hist}
    base.with_suffix(".json").write_text(json.dumps(data, indent=2, ensure_ascii=False))

    # The numbers are safe on disk before plotting is attempted.
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("WARNING: matplotlib is missing, no .png written")
        return base

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 4.5))
    ax1.plot([h[0] for h in hist], [h[1] for h in hist], "o-")
    ax1.axhline(res["floor_db"], color="gray", ls="--", label="measurement floor")
    ax1.set_ylabel("Residual vs disturbance [dB]")
    ax1.set_title("Cancellation per step")
    ax1.tick_params(axis="x", rotation=45)
    freqs = np.fft.rfftfreq(N, 1 / FS) / 1e6
    for x, name in ((before, "disturbance only"), (after, "with cancellation")):
        mag = 2 * np.abs(np.fft.rfft(x)) / N / FULL_SCALE
        ax2.plot(freqs, 20 * np.log10(np.maximum(mag, 1e-8)), lw=0.8, label=name)
    ax2.set_xlim(0, 4 * f / 1e6)
    ax2.set_xlabel("Frequency [MHz]")
    ax2.set_ylabel("Level [dBFS]")
    ax2.set_title(f"IN1 spectrum, tone {f / 1e6:.4f} MHz")
    for ax in (ax1, ax2):
        ax.grid(alpha=0.4)
        ax.legend()
    fig.tight_layout()
    fig.savefig(base.with_suffix(".png"), dpi=130)
    return base


def preflight(args, k, f):
    print("=== PREFLIGHT ===")
    problems = []
    rp = None
    try:
        rp = RedPitaya(args.host, args.port)
        print("*IDN? ->", rp.query("*IDN?"))
        rp.query("SYST:ERR?")   # drop an error left by an earlier session
        cmds = rp.setup_commands(f) + rp.source_commands(1, args.amp, 0)
        cmds += rp.source_commands(2, 0, 0) + ["OUTPUT1:STATE ON", "OUTPUT2:STATE ON"]
        for cmd in cmds:
            try:
                rp.cfg(cmd)
                print(f"  ok    {cmd}")
            except ScpiError as e:
                problems.append(str(e))
                print(f"  ERROR {e}")
        time.sleep(args.settle)
        x = rp.capture(checked=True)
        peak = check_peak(x)
        level = abs(Experiment(rp, args, k, f).tone(x))
        print(f"  capture: {x.size} samples, peak {peak} codes, tone {level:.0f} codes")
    except (OSError, ScpiError, StopMeasurement, ValueError) as e:
        problems.append(f"{type(e).__name__}: {e}")
    finally:
        if rp:
            rp.close()
    if problems:
        print("PROBLEMS:")
        for p in problems:
            print("  -", p)
        return 1
    print("all commands accepted, capture works")
    return 0


def parse_args():
    ap = argparse.ArgumentParser(description="Single-tone wave cancellation on Red Pitaya")
    ap.add_argument("--host", default="192.168.1.11", help="board IP address")
    ap.add_argument("--port", type=int, default=5000, help="SCPI port")
    ap.add_argument("--freq", type=float, default=3e6, help="tone frequency in Hz (max 5e6)")
    ap.add_argument("--amp", type=float, default=0.3, help="OUT1 amplitude in V (max 0.5)")
    ap.add_argument("--avg", type=int, default=4, help="captures averaged per measurement")
    ap.add_argument("--settle", type=float, default=0.1, help="wait after output change in s")
    ap.add_argument("--iters", type=int, default=6, help="refinement steps")
    ap.add_argument("--check", action="store_true", help="test every SCPI command and one capture")
    ap.add_argument("--sim", action="store_true", help="run without the board")
    ap.add_argument("--tag", default="", help="free text stored in the result file")
    ap.add_argument("--hold", type=float, default=0, metavar="SEC",
                    help="freeze w after adaptation and measure for SEC seconds")
    ap.add_argument("--hold-step", type=float, default=10, metavar="SEC",
                    help="time between hold measurements")
    ap.add_argument("--track", type=int, choices=(0, 1), default=1,
                    help="1 = also test a disturbance change, 0 = skip it")
    ap.add_argument("--out-dir", default=".", help="folder for result files")
    a = ap.parse_args()
    if not 0 < a.amp <= MAX_AMP:
        ap.error(f"--amp {a.amp} refused: must be above 0 and at most {MAX_AMP} V")
    if not 0 < a.freq <= MAX_FREQ:
        ap.error(f"--freq {a.freq:g} refused: must be above 0 and at most {MAX_FREQ:g} Hz "
                 "(unshielded wires pick up interference above that)")
    if a.avg < 1 or a.hold_step <= 0:
        ap.error("--avg must be at least 1 and --hold-step above 0")
    return a


def main():
    args = parse_args()
    # Turn a kill signal into an exception so that "finally" still runs.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("terminated"))
    k = max(1, round(args.freq * N / FS))
    f = k * FS / N
    print(f"tone: {f:.2f} Hz (bin k={k})")
    if args.check and not args.sim:
        return preflight(args, k, f)

    dev = None
    try:
        dev = Simulator() if args.sim else RedPitaya(args.host, args.port)
        res, hist, before, after = Experiment(dev, args, k, f).run()
    except StopMeasurement as e:
        print(e)
        return 2
    except (OSError, ScpiError) as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 1
    finally:
        if dev:
            dev.close()

    print("\n=== RESULT ===" + ("  (SIMULATION)" if args.sim else ""))
    print(f"measurement floor : {res['floor_db']:7.1f} dB")
    print(f"disturbance only  : {res['disturbance_codes']:7.1f} codes")
    print(f"naive 180 deg     : {res['naive_db']:7.1f} dB")
    print(f"adaptive          : {res['adaptive_db']:7.1f} dB")
    print(f"control, OUT2 = 0 : {res['control_out2_zero_db']:7.1f} dB")
    if args.hold > 0:
        print(f"po {args.hold / 60:g} min: {res['hold'][-1][1]:.1f} dB")
    if args.track:
        print(f"disturbance +30 deg: {res['track_frozen_db']:.1f} dB frozen, "
              f"{res['track_readapted_db']:.1f} dB after re-adapting")
    base = save(args, f, k, res, hist, before, after)
    print(f"saved: {base}.*")
    return 0


if __name__ == "__main__":
    sys.exit(main())
