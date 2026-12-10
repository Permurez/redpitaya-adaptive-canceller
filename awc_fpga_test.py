#!/usr/bin/env python3
"""Tests of the AWC FPGA block (fpga/rp/awc_sys.v) on the Red Pitaya.

Wiring (as prototype 3, both input jumpers LV):
    OUT1 --+-- wire ------------> IN1   (reference)
           +-- ~1k --+
    OUT2 ---- ~1k ---+-- N -----> IN2   (residual)

OUT1 is the board generator (SCPI), OUT2 comes from awc_sys.
Registers are read and written over SSH with /opt/redpitaya/bin/monitor.

Steps:
    load     copy a .bit.bin to /tmp on the board and program it
    restore  load the factory v0.94 again
    regs     print the awc_sys registers
    gen      generator check: OUT1 tone, IN1 level and worst spur (any bitstream)
    delay    mode 1 (IN1 -> OUT2): loop latency from phase vs frequency
    cancel   mode 2: tone level on IN2 with the block off and on

Never restart the SCPI service while our bitstream is loaded: it runs
"overlay.sh v0.94" on start and replaces it.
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

import awc_wired_proto as base
from awc_wired_proto import FS, FULL_SCALE, N

BASE_ADDR = 0x40300000
REG = {"mode": 0x00, "s_delay": 0x04, "mu_shift": 0x08, "w0": 0x0C, "w1": 0x10, "id": 0x14,
       "filt_en": 0x18}
AWC_ID = 0x41574331
MONITOR = "/opt/redpitaya/bin/monitor"
FACTORY_DTBO = "/opt/redpitaya/fpga/z10_125/v0.94/fpga.dtbo"
TONE_AMP = 0.3        # V on OUT1, CLAUDE.md limit
MIN_LEVEL = 100       # codes, below this a wire is probably missing


def coherent(f):
    """Nearest frequency with a whole number of periods in one capture."""
    return round(f * N / FS) * FS / N


def phasor(x, f):
    return 2 / N * np.sum(x * np.exp(-2j * np.pi * f / FS * np.arange(N)))


def worst_spur_dbc(x, f):
    """Largest spectral line other than DC and the tone, relative to the tone."""
    spec = np.abs(np.fft.rfft(x * np.hanning(N)))
    k = int(round(f * N / FS))
    tone = spec[k - 3:k + 4].max()
    mask = np.ones(spec.size, bool)
    mask[:8] = False
    mask[k - 6:k + 7] = False
    j = int(np.argmax(np.where(mask, spec, 0)))
    return float(20 * np.log10(spec[j] / tone)), float(j * FS / N)


class Fpga:
    """Bitstream loading and register access over SSH."""

    def __init__(self, host):
        self.host = host

    def ssh(self, cmd):
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                            f"root@{self.host}", cmd], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise base.ScpiError(f"ssh '{cmd}': {r.stderr.strip() or r.stdout.strip()}")
        return r.stdout.strip()

    def read(self, name):
        v = int(self.ssh(f"{MONITOR} {BASE_ADDR + REG[name]:#x}"), 16)
        return v - (1 << 32) if v >= 1 << 31 else v

    def write(self, name, value):
        self.ssh(f"{MONITOR} {BASE_ADDR + REG[name]:#x} {value:#x}")
        if name in ("mode", "s_delay", "mu_shift", "filt_en") and self.read(name) != value:
            raise base.ScpiError(f"register {name} did not take {value}")

    def is_awc(self):
        return self.read("id") == AWC_ID

    def load(self, path):
        path = Path(path)
        # The factory overlay asks the kernel for a firmware file named fpga.bin.
        folder = f"/tmp/awc_fpga/{path.name.split('.')[0]}"
        remote = f"{folder}/fpga.bin"
        self.ssh(f"mkdir -p {folder}")
        r = subprocess.run(["scp", "-o", "BatchMode=yes", str(path), f"root@{self.host}:{remote}"],
                           capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise base.ScpiError(f"scp: {r.stderr.strip()}")
        # Same steps as overlay.sh: drop the old overlay, program, add the overlay.
        lines = int(self.ssh("dmesg | wc -l"))
        out = self.ssh("rmdir /configfs/device-tree/overlays/Full 2>/dev/null; "
                       f"/opt/redpitaya/bin/fpgautil -b {remote} -o {FACTORY_DTBO} -n Full; "
                       "cat /sys/class/fpga_manager/fpga0/state")
        new = self.ssh(f"dmesg | tail -n +{lines + 1}")
        if "fail" in new.lower() or not out.endswith("operating"):
            raise base.ScpiError(f"bitstream not loaded:\n{new}\n{out}")
        return self.ssh(f"md5sum {remote}").split()[0]

    def restore(self):
        self.ssh("/opt/redpitaya/sbin/overlay.sh v0.94")


class Board(base.RedPitaya):
    def prepare(self, f):
        self.setup(f)
        self.cfg("ACQ:SOUR2:GAIN LV")
        self.set_source(1, TONE_AMP, 0)
        self.set_source(2, 0, 0)
        self.cfg("OUTPUT2:STATE OFF")   # generator part of OUT2 silent
        self.cfg("OUTPUT1:STATE ON")
        self.cfg("SOUR1:TRig:INT")

    def tone(self, f):
        self.cfg(f"SOUR1:FREQ:FIX {f:.3f}")
        self.cfg("SOUR1:TRig:INT")   # OS 3.00 stops the output on a frequency change

    def capture_both(self):
        # Immediate trigger: the generator keeps running, so the FPGA loop
        # is not disturbed by a restart of the tone.
        self.send("ACQ:START")
        self.send("ACQ:TRig NOW")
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
    """Board model: two paths, a loop latency and an ideal LMS."""
    LATENCY = 31                       # IN1 -> IN2 through mode 1, samples

    def __init__(self):
        self.rng = np.random.default_rng()
        self.regs = {"mode": 0, "s_delay": 34, "mu_shift": 2, "w0": 0, "w1": 0, "id": AWC_ID,
                     "filt_en": 1}
        self.f = 3e6

    # Fpga part
    def read(self, name):
        return self.regs[name]

    def write(self, name, value):
        self.regs[name] = value

    def is_awc(self):
        return True

    # Board part
    def prepare(self, f):
        self.f = f

    def tone(self, f):
        self.f = f

    def outputs(self, on):
        pass

    def capture_both(self):
        n = np.arange(N) + self.rng.integers(1 << 20)
        w = 2 * np.pi * self.f / FS
        out1 = TONE_AMP * FULL_SCALE * np.exp(1j * w * n)
        in1 = 0.95 * out1 * np.exp(-1j * w * 2)
        in2 = 0.50 * out1 * np.exp(-1j * w * 3)
        mode = self.regs["mode"]
        if mode == 1:
            in2 = in2 + 0.45 * in1 * np.exp(-1j * w * self.LATENCY)
        elif mode == 2:
            err = abs(self.regs["s_delay"] - (self.LATENCY + 3))
            in2 = in2 * (1e-3 if err <= 2 else 0.05 if err <= 4 else 1.5)
        noise = lambda: self.rng.normal(0, 3, N)
        return [np.round(np.imag(in1) + noise()), np.round(np.imag(in2) + noise())]

    def close(self):
        self.regs["mode"] = 0


class Tests:
    def __init__(self, dev, fpga, args):
        self.dev, self.fpga, self.args = dev, fpga, args

    def listen(self, f):
        """Averaged IN1 and IN2 phasors and the last raw capture."""
        time.sleep(self.args.settle)
        p = np.zeros(2, complex)
        for _ in range(self.args.avg):
            xs = self.dev.capture_both()
            for x in xs:
                base.check_peak(x)
            # IN2 relative to IN1, so the random capture phase cancels.
            ref = phasor(xs[0], f)
            p += [abs(ref), phasor(xs[1], f) * abs(ref) / ref]
        return p / self.args.avg, xs

    def require_awc(self):
        if not self.fpga.is_awc():
            raise base.StopMeasurement("STOP: AWC block not found (ID register), load the bitstream first")

    def gen(self, freqs):
        rows = []
        print("\n  f [MHz]  IN1 [codes]  IN2 [codes]  worst spur on IN1 [dBc] at [MHz]")
        for f in freqs:
            self.dev.tone(f)
            p, xs = self.listen(f)
            if abs(p[0]) < MIN_LEVEL:
                raise base.StopMeasurement(f"STOP: IN1 only {abs(p[0]):.1f} codes, check the wires")
            spur, at = worst_spur_dbc(xs[0], f)
            rows.append({"f_hz": f, "in1_codes": float(abs(p[0])), "in2_codes": float(abs(p[1])),
                         "spur_dbc": spur, "spur_hz": at})
            print(f"  {f / 1e6:7.3f}  {abs(p[0]):11.1f}  {abs(p[1]):11.1f}  {spur:23.1f}  {at / 1e6:8.2f}")
        return {"rows": rows}

    def delay(self, freqs):
        self.require_awc()
        rows = []
        print("\n  f [MHz]  |H|     phase [deg]")
        for f in freqs:
            self.dev.tone(f)
            self.fpga.write("mode", 0)
            p0, _ = self.listen(f)
            self.fpga.write("mode", 1)
            p1, _ = self.listen(f)
            self.fpga.write("mode", 0)
            if abs(p1[0]) < MIN_LEVEL:
                raise base.StopMeasurement(f"STOP: IN1 only {abs(p1[0]):.0f} codes, check the wires")
            h = p1[1] / p1[0] - p0[1] / p0[0]    # OUT2 part of IN2, per unit of IN1
            rows.append({"f_hz": f, "h": [h.real, h.imag]})
            print(f"  {f / 1e6:7.3f}  {abs(h):5.3f}  {np.degrees(np.angle(h)):11.1f}")
        f = np.array([r["f_hz"] for r in rows])
        phase = np.unwrap([np.angle(complex(*r["h"])) for r in rows])
        slope, phi0 = np.polyfit(f, phase, 1)
        tau = -slope / (2 * np.pi)
        resid = np.degrees(phase - (slope * f + phi0))
        samples = tau * FS
        s_delay = int(round(samples)) + 3
        phi0 = (np.degrees(phi0) + 180) % 360 - 180
        print(f"\nloop latency: {tau * 1e9:.1f} ns = {samples:.2f} samples")
        print(f"phase at 0 Hz: {phi0:.1f} deg (near 0 = no sign flip), fit error max {np.max(np.abs(resid)):.1f} deg")
        print(f"suggested s_delay = {s_delay}")
        if abs(phi0) > 45:
            print("WARNING: the OUT2 -> IN2 path flips or turns the phase, LMS may diverge")
        return {"rows": rows, "latency_ns": tau * 1e9, "latency_samples": samples,
                "phase0_deg": phi0, "fit_err_max_deg": float(np.max(np.abs(resid))),
                "s_delay_suggested": s_delay}

    def cancel(self, freqs):
        self.require_awc()
        a = self.args
        self.fpga.write("mode", 0)
        self.fpga.write("s_delay", a.s_delay)
        self.fpga.write("mu_shift", a.mu_shift)
        rows = []
        print(f"\ns_delay {a.s_delay}, mu_shift {a.mu_shift}")
        print("  f [MHz]  off [codes]  on [codes]  cancellation [dB]   w0      w1")
        for f in freqs:
            self.dev.tone(f)
            self.fpga.write("mode", 0)
            off, _ = self.listen(f)
            self.fpga.write("mode", 2)
            on, _ = self.listen(f)
            w0, w1 = self.fpga.read("w0") / 16384, self.fpga.read("w1") / 16384
            self.fpga.write("mode", 0)
            if abs(off[1]) < MIN_LEVEL:
                raise base.StopMeasurement(f"STOP: IN2 only {abs(off[1]):.0f} codes, check the wires")
            dbv = 20 * np.log10(max(abs(on[1]), 1e-3) / abs(off[1]))
            rows.append({"f_hz": f, "off_codes": float(abs(off[1])), "on_codes": float(abs(on[1])),
                         "cancellation_db": float(dbv), "w0": w0, "w1": w1})
            print(f"  {f / 1e6:7.3f}  {abs(off[1]):11.1f}  {abs(on[1]):10.2f}  {dbv:17.1f}  {w0:6.3f}  {w1:6.3f}")
            if dbv > 3:
                print("WARNING: IN2 grew with the block on (wrong s_delay or sign?), stopping")
                break
        return {"rows": rows}

    def track(self, freqs):
        """Live tracking: the block stays on while the tone jumps between
        frequencies, instead of switching off and on at each one."""
        self.require_awc()
        a = self.args
        self.fpga.write("mode", 0)
        self.fpga.write("s_delay", a.s_delay)
        self.fpga.write("mu_shift", a.mu_shift)
        self.dev.tone(freqs[0])
        self.fpga.write("mode", 2)
        rows = []
        print(f"\ns_delay {a.s_delay}, mu_shift {a.mu_shift}, block stays on while the tone jumps")
        print("  f [MHz]  right after jump [codes]  ~1 s later [codes]")
        for f in freqs:
            self.dev.tone(f)
            p0, xs = self.listen(f)
            base.check_peak(xs[0])
            base.check_peak(xs[1])
            time.sleep(1.0)
            p1, xs = self.listen(f)
            base.check_peak(xs[0])
            base.check_peak(xs[1])
            rows.append({"f_hz": f, "right_after_codes": float(abs(p0[1])),
                         "after_1s_codes": float(abs(p1[1]))})
            print(f"  {f / 1e6:7.3f}  {abs(p0[1]):24.2f}  {abs(p1[1]):17.2f}")
            if abs(p1[1]) > 3000:
                print("WARNING: residual still high 1 s after the jump, stopping")
                break
        self.fpga.write("mode", 0)
        return {"rows": rows}


def save(args, step, result):
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"awc_fpga_{step}_{datetime.now():%Y%m%d_%H%M%S}.json"
    data = {"simulated": args.sim, "params": vars(args), "step": step, **result}
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    return path


def parse_args():
    ap = argparse.ArgumentParser(description="Tests of the AWC FPGA block on the Red Pitaya")
    ap.add_argument("step", choices=["load", "restore", "regs", "gen", "delay", "cancel", "track"])
    ap.add_argument("--bit", help="bitstream (.bit.bin) for the load step")
    ap.add_argument("--host", default="192.168.1.11", help="board IP address")
    ap.add_argument("--port", type=int, default=5000, help="SCPI port")
    ap.add_argument("--freqs", default="1,3,5", help="tone frequencies in MHz, comma separated")
    ap.add_argument("--avg", type=int, default=4, help="captures averaged per measurement")
    ap.add_argument("--settle", type=float, default=0.1, help="wait after a change in s")
    ap.add_argument("--s-delay", type=int, default=19, help="loop latency register for cancel (measured 2026-12-09)")
    ap.add_argument("--mu-shift", type=int, default=2, help="adaptation step register for cancel")
    ap.add_argument("--sim", action="store_true", help="run without the board")
    ap.add_argument("--tag", default="", help="free text stored in the result file")
    ap.add_argument("--out-dir", default=".", help="folder for result files")
    a = ap.parse_args()
    a.freq_list = [coherent(float(v) * 1e6) for v in a.freqs.split(",")]
    if any(f < 1e6 - 1e4 or f > base.MAX_FREQ + 1e4 for f in a.freq_list):
        ap.error("frequencies must be within 1-5 MHz")
    if a.step == "load" and not a.bit:
        ap.error("load needs --bit")
    if not 0 <= a.s_delay < 64 or not 0 <= a.mu_shift < 16:
        ap.error("s_delay 0-63, mu_shift 0-15")
    return a


def main():
    args = parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("terminated"))
    fpga = Simulator() if args.sim else Fpga(args.host)

    if args.step in ("load", "restore", "regs"):
        try:
            if args.step == "load" and not args.sim:
                print(f"loaded {args.bit}, md5 on board {fpga.load(args.bit)}")
            elif args.step == "restore" and not args.sim:
                fpga.restore()
                print("factory v0.94 loaded")
            ok = fpga.is_awc()
            print(f"AWC block present: {ok}")
            if ok:
                for name in REG:
                    v = fpga.read(name)
                    print(f"  {name:8s} {v:#x}" if name == "id" else f"  {name:8s} {v}")
        except (OSError, subprocess.SubprocessError, base.ScpiError) as e:
            print(f"ERROR: {type(e).__name__}: {e}")
            return 1
        return 0

    dev, result = None, None
    try:
        dev = fpga if args.sim else Board(args.host, args.port)
        dev.prepare(args.freq_list[0])
        tests = Tests(dev, fpga, args)
        result = getattr(tests, args.step)(args.freq_list)
    except base.StopMeasurement as e:
        print(e)
        return 2
    except (OSError, subprocess.SubprocessError, base.ScpiError) as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 1
    finally:
        try:
            if args.step in ("delay", "cancel", "track") and fpga.is_awc():
                fpga.write("mode", 0)
        except Exception as e:
            print(f"WARNING: could not switch the block off: {e}")
        if dev:
            dev.close()
    print(f"saved: {save(args, args.step, result)}" + ("  (SIMULATION)" if args.sim else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
