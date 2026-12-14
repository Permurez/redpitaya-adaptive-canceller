#!/usr/bin/env python3
"""Frequency sweeps and DC-offset tests of the FPGA canceller (fpga/rp/awc_sys.v).

Builds on awc_fpga_test.py (left unchanged) and adds what work above 5 MHz needs:
a path scan with the canceller silent, an s_delay chosen per frequency from the
mode 1 phase, stops for loop oscillation, and two tests of the DC-offset
explanation of the residual floor (OUT1 DC offset sweep, mu sweep with the 2f line).

Wiring (prototype 3, both input jumpers LV):
    OUT1 --+-- wire ------------> IN1   (reference)
           +-- 1k ---+
    OUT2 ---- 1k ----+-- N -----> IN2   (residual)

Steps:
    check    board state only: SSH, SCPI, AWC ID, registers, scope calibration
    dc       DC levels on IN1/IN2 with both outputs off, mode 0 and mode 1
    paths    canceller silent: OUT1 -> IN1/IN2, then OUT2 -> IN1 (leakage) and -> IN2
    path     mode 1: OUT2 -> IN2 phase per frequency and the best s_delay for it
    cancel   mode 2: tone on IN2 with the canceller off and on, per frequency
    offset   mode 2 at fixed frequencies while the OUT1 DC offset is stepped
    mu       mode 2 at fixed frequencies for several mu_shift values, with the 2f line

Frequencies above 5 MHz need --allow-high. In modes 1 and 2 they also need a
paths scan on the board (leakage below MAX_LEAK) and, for mode 2, a path scan.
Never restart the SCPI service while our bitstream is loaded: it reloads the
factory FPGA. Every step ends with the canceller off and both outputs off.
"""
import argparse
import json
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import numpy as np

import awc_fpga_test as fpga_test
import awc_wired_proto as base
from awc_wired_proto import FS, FULL_SCALE, N, ScpiError, StopMeasurement

TAP = 10                  # awc_lms.v parameter of the loaded bitstream
OUT1_MAX = 0.3            # V, OUT1 amplitude + |offset|
OUT2_MAX = 0.5            # V, OUT2 generator (paths step)
F_MIN, F_LOW = 1e6, 5e6
F_MAX_GEN = 30e6          # canceller silent
F_MAX_LOOP = 17.5e6       # modes 1 and 2, current bitstream
MAX_LEAK = 0.5            # |OUT2 -> IN1| allowed at a mode 1/2 tone above F_LOW
LOOP_MARGIN = 0.8         # worst-case mode 2 gain around the OUT2 -> IN1 leak
MIN_SIN = 0.3             # |sin(2 pi f TAP / FS)|: two taps cannot set the phase near k * 6.25 MHz
W_STOP = 7.9              # weights saturate at +-8
SPUR_BAND = (15e6, 30e6)  # where loop oscillation showed up on 2026-12-09
SPUR_STOP = 30            # codes, any line in SPUR_BAND that is not a tone harmonic
S_DELAY_LOW = 19          # measured 2026-12-10 at 1-5 MHz
SCOPE_CALIB = {"in1_offset": 0x40100200, "in1_gain": 0x40100204,
               "in2_offset": 0x40100208, "in2_gain": 0x4010020C}
DEFAULT_AMP = {"check": 0.0, "dc": 0.0, "paths": 0.1, "path": 0.1, "cancel": 0.3, "offset": 0.28, "mu": 0.3}


# ---------------------------------------------------------------- signal tools

def lines(x, f, n_harm=8):
    """Line amplitudes in codes (Hann window), their frequencies, and a mask
    that hides DC and the first n_harm harmonics of the tone."""
    win = np.hanning(N)
    spec = 2 * np.abs(np.fft.rfft((x - x.mean()) * win)) / win.sum()
    freqs = np.fft.rfftfreq(N, 1 / FS)
    mask = np.ones(spec.size, bool)
    mask[:8] = False
    for h in range(1, n_harm + 1):
        fh = (h * f) % FS
        k = int(round(min(fh, FS - fh) * N / FS))
        mask[max(0, k - 6):k + 7] = False
    return spec, freqs, mask


def worst_line(x, f, band=None):
    spec, freqs, mask = lines(x, f)
    if band:
        mask &= (freqs >= band[0]) & (freqs <= band[1])
    if not mask.any():
        return 0.0, 0.0
    j = int(np.argmax(np.where(mask, spec, 0)))
    return float(spec[j]), float(freqs[j])


def sin_theta(f):
    return abs(np.sin(2 * np.pi * f * TAP / FS))


def ma_gain(f):
    """|H| of the 5-sample moving average on IN1 (filt_en = 1)."""
    x = np.pi * f / FS
    return 1.0 if x == 0 else abs(np.sin(5 * x) / (5 * np.sin(x)))


def best_s_delay(h, f, around=S_DELAY_LOW):
    """s_delay whose delay (s_delay - 3 samples) matches the phase of the mode 1
    path h at f within 25 deg. A whole period more also matches a steady tone,
    but a longer loop delay leaves less stability margin, so the value nearest
    `around` (the latency measured at low frequency) wins."""
    w = 2 * np.pi * f / FS
    best = None
    for s in range(around - 6, around + 11):
        err = float(np.angle(h * np.exp(1j * w * (s - 3))))
        key = (abs(err) > np.radians(25), abs(s - around), abs(err))
        if best is None or key < best[0]:
            best = (key, s, err)
    return best[1], float(np.degrees(best[2]))


def parse_list(text, scale=1.0):
    """'1,3,5' or 'start:stop:step' (stop included), times scale."""
    out = []
    for part in text.split(","):
        if ":" in part:
            a, b, s = (float(v) for v in part.split(":"))
            out += list(np.arange(a, b + s / 2, s))
        else:
            out.append(float(part))
    return [v * scale for v in out]


# ---------------------------------------------------------------- board access

class Fpga(fpga_test.Fpga):
    """Register access over one shared SSH connection instead of a login per call.
    If the shared connection cannot be set up, plain SSH is used instead."""
    mux = ["-o", "ControlMaster=auto", "-o", "ControlPersist=60",
           "-o", f"ControlPath={tempfile.gettempdir()}/awc-ssh-%C"]

    def _run(self, cmd, extra):
        return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", *extra,
                               f"root@{self.host}", cmd], capture_output=True, text=True, timeout=60)

    def ssh(self, cmd):
        r = self._run(cmd, self.mux)
        if r.returncode != 0 and self.mux:
            plain = self._run(cmd, [])
            if plain.returncode == 0:
                print(f"note: shared SSH connection not available ({r.stderr.strip()[:80]}), using plain SSH")
                self.mux = []
            r = plain
        if r.returncode != 0:
            raise ScpiError(f"ssh '{cmd}': {r.stderr.strip() or r.stdout.strip()}")
        return r.stdout.strip()

    def read_addr(self, addr):
        return int(self.ssh(f"{fpga_test.MONITOR} {addr:#x}"), 16)


class Board(fpga_test.Board):
    def prepare(self, f):
        self.setup(f)                    # resets both generators and the acquisition
        self.cfg("ACQ:SOUR2:GAIN LV")
        for ch in (1, 2):
            self.set_source(ch, 0, 0)
            self.cfg(f"OUTPUT{ch}:STATE OFF")

    def source(self, ch, f, amp, offset=0.0):
        """Generator channel ch; amp 0 switches it off."""
        if amp <= 0:
            self.cfg(f"OUTPUT{ch}:STATE OFF")
            return
        self.cfg(f"SOUR{ch}:FREQ:FIX {f:.3f}")
        self.cfg(f"SOUR{ch}:VOLT {amp:.6f}")
        self.cfg(f"SOUR{ch}:VOLT:OFFS {offset:.6f}")
        self.cfg(f"OUTPUT{ch}:STATE ON")
        self.cfg(f"SOUR{ch}:TRig:INT")   # OS 3.00 stops the output on a frequency change


class Sim:
    """Board model for --sim. Assumed values, not measurements: OUT1 -> IN1 0.95,
    OUT1 -> N 0.50, OUT2 -> N 0.545 after 15 samples, node low-pass at 12 MHz,
    OUT2 -> IN1 leakage 0.6 % at 3 MHz rising with f, IN1 -> IN2 crosstalk -55 dB,
    ADC noise 3 codes. DC offsets as fitted on 2026-12-14 to the 1-5 MHz board
    results: IN1 +31 codes; IN2 -190 codes in total, of which the split between
    the IN2 ADC and the OUT2 DAC is a guess. Port resonances above ~18 MHz are
    not modelled. The LMS arithmetic follows awc_lms.v (shifts, rounding, limits)."""
    A1, D1 = 0.95, 2
    G1, D2 = 0.50, 3
    G2, P = 0.545, 15
    ALPHA = 1 - np.exp(-2 * np.pi * 12e6 / FS)
    KL = 0.042
    XT = 10 ** (-55 / 20)
    NOISE = 3.0
    R0, E_ADC, DAC2 = 31, -60, -239

    def __init__(self, seed=1):
        self.rng = np.random.default_rng(seed)
        self.regs = {"mode": 0, "s_delay": 34, "mu_shift": 2, "filt_en": 1}
        self.gen = {1: None, 2: None}
        self.t, self.w, self.vn = 0, [0, 0], 0.0
        self.ref, self.raw1, self.o2 = [0] * 128, [0] * 4, [0] * (self.P + 2)
        self.fresh = True

    # register side
    def read(self, name):
        if name in ("w0", "w1"):
            return self.w[int(name[1])] >> 14
        return fpga_test.AWC_ID if name == "id" else self.regs[name]

    def write(self, name, value):
        self.regs[name] = value
        if name == "mode" and value != 2:
            self.w = [0, 0]
        self.fresh = True

    def is_awc(self):
        return True

    def read_addr(self, addr):
        values = {0x40100200: -self.R0, 0x40100204: 0x8000, 0x40100208: -self.E_ADC, 0x4010020C: 0x8000}
        return values.get(addr, 0) & 0xFFFF

    # SCPI side
    def prepare(self, f):
        self.gen = {1: None, 2: None}
        self.fresh = True

    def source(self, ch, f, amp, offset=0.0):
        self.gen[ch] = (f, amp, offset) if amp > 0 else None
        self.fresh = True

    def capture_both(self):
        pre = 60000 if self.fresh else 2000
        self.fresh = False
        return self._run(pre)

    def close(self):
        self.gen = {1: None, 2: None}
        self.write("mode", 0)

    def _wave(self, ch, n, delay):
        if self.gen[ch] is None:
            return np.zeros(n)
        f, amp, off = self.gen[ch]
        t = np.arange(self.t, self.t + n) - delay
        return FULL_SCALE * (amp * np.sin(2 * np.pi * f / FS * t) + off)

    def _run(self, pre):
        n = pre + N
        mode, ms, fe = self.regs["mode"], self.regs["mu_shift"], self.regs["filt_en"]
        d0 = self.regs["s_delay"] - 3
        d1 = d0 + TAP
        warm = pre - 10000 if pre > 20000 else 0   # adapt faster first, so --sim stays quick
        ms_warm = max(0, ms - 2)
        out1_in1 = self.A1 * self._wave(1, n, self.D1)
        b1 = (out1_in1 + self.R0 + self.rng.normal(0, self.NOISE, n)).tolist()
        n1 = (self.G1 * self._wave(1, n, self.D2)).tolist()
        b2 = (self.XT * out1_in1 + self.E_ADC + self.rng.normal(0, self.NOISE, n)).tolist()
        g2 = (self._wave(2, n, 0) + self.DAC2).tolist()
        ref, raw1, o2 = self.ref, self.raw1, self.o2
        w0, w1 = self.w
        c0, c1 = w0 >> 14, w1 >> 14
        vn, a, P, kl, g = self.vn, self.ALPHA, self.P, self.KL, self.G2
        wmax = (1 << 31) - 1
        x1s, x2s = [], []
        for i in range(n):
            r1 = min(8191, max(-8192, int(round(b1[i] + kl * (o2[-1] - o2[-2])))))
            vn += a * (n1[i] + g * o2[-P] - vn)
            r2 = min(8191, max(-8192, int(round(vn + b2[i]))))
            if fe:
                rn = ((raw1[-4] + raw1[-3] + raw1[-2] + raw1[-1] + r1) * 52429 + 131072) >> 18
            else:
                rn = r1
            raw1.append(r1)
            ref.append(rn)
            if mode == 2:
                y = min(4096, max(-4096, (c0 * rn + c1 * ref[-1 - TAP] + 8192) >> 14))
                sh = ms_warm if i < warm else ms
                w0 = min(wmax, max(-wmax, w0 - ((r2 * ref[-1 - d0]) >> sh)))
                w1 = min(wmax, max(-wmax, w1 - ((r2 * ref[-1 - d1]) >> sh)))
                c0, c1 = w0 >> 14, w1 >> 14
            else:
                y = r1 if mode == 1 else 0
            o2.append(min(8191, max(-8192, int(y + g2[i]))))
            if i >= pre:
                x1s.append(r1 - self.R0)       # the scope removes the ADC offsets
                x2s.append(r2 - self.E_ADC)
            if len(ref) > 4096:
                del ref[:-200], raw1[:-8], o2[:-(P + 4)]
        self.t += n
        self.w, self.vn = [w0, w1], vn
        return [np.array(x1s, float), np.array(x2s, float)]


# ---------------------------------------------------------------- measurements

class Steps:
    def __init__(self, dev, fpga, args):
        self.dev, self.fpga, self.args = dev, fpga, args
        loop = args.step in ("path", "cancel", "offset", "mu")
        self.leak_rows = self.load_rows("paths", "leak") if loop else []
        self.path_rows = self.load_rows("path", "s_delay_best") if loop and args.step != "path" else []

    def load_rows(self, step, need):
        """Rows of the newest result file of `step` in --out-dir that has `need`
        in its rows, from the same kind of run (board or --sim)."""
        for p in sorted(Path(self.args.out_dir).glob(f"awc_sweep_*{step}_*.json"), reverse=True):
            data = json.loads(p.read_text())
            if (data.get("step") == step and data.get("simulated") == self.args.sim
                    and data["rows"] and all(need in r for r in data["rows"])):
                print(f"using {p.name}")
                return data["rows"]
        return []

    @staticmethod
    def nearest(rows, f, tol):
        if not rows:
            return None
        r = min(rows, key=lambda r: abs(r["f_hz"] - f))
        return r if abs(r["f_hz"] - f) <= tol else None

    # ---------- safety checks before a tone is played with the loop closed
    def check_high(self, f, mode):
        if f <= F_LOW + 1e4:
            return
        if f > F_MAX_LOOP + 1e4:
            raise StopMeasurement(f"STOP: {f / 1e6:.2f} MHz is above the {F_MAX_LOOP / 1e6:g} MHz limit for modes 1 and 2")
        r = self.nearest(self.leak_rows, f, 0.6e6)
        if r is None:
            raise StopMeasurement(f"STOP: no leakage measurement near {f / 1e6:.2f} MHz, run the paths step first")
        if r["leak"] >= MAX_LEAK:
            raise StopMeasurement(f"STOP: OUT2 -> IN1 leakage {r['leak']:.2f} at {r['f_hz'] / 1e6:.2f} MHz")
        if mode == 2:
            if self.args.filt_en != 1:
                raise StopMeasurement("STOP: above 5 MHz the IN1 filter must stay on (filt_en 1)")
            if sin_theta(f) < MIN_SIN:
                raise StopMeasurement(f"STOP: {f / 1e6:.2f} MHz is too close to k * 6.25 MHz for two taps")
            far = [r for r in self.leak_rows if r["f_hz"] >= 25e6]
            if not far:
                raise StopMeasurement("STOP: the leakage scan must reach 25 MHz before mode 2 above 5 MHz")
            # Gain around the leak: |L| * |MA filter| * (|w0| + |w1|), with |w| <= ~1/|sin|.
            worst = max(r["leak"] * ma_gain(r["f_hz"]) for r in self.leak_rows)
            if worst * 2 / sin_theta(f) >= LOOP_MARGIN:
                raise StopMeasurement(f"STOP: leakage loop gain could reach {worst * 2 / sin_theta(f):.2f}")

    def s_delay_for(self, f):
        if self.args.s_delay != "auto":
            return int(self.args.s_delay)
        r = self.nearest(self.path_rows, f, 0.3e6)
        if r is not None:
            return r["s_delay_best"]
        if f <= F_LOW + 1e4:
            return S_DELAY_LOW
        raise StopMeasurement(f"STOP: no mode 1 path measurement near {f / 1e6:.2f} MHz, run the path step first")

    # ---------- capture and averaging
    def listen(self, f, ref_ch=1, loop=False):
        """Average --avg captures. Phasors are relative to the phase of IN<ref_ch>,
        so the random start of each capture cancels. loop=True adds the stops
        for a closed loop (modes 1 and 2)."""
        time.sleep(self.args.settle)
        acc = np.zeros(3, complex)
        mags = []
        for _ in range(self.args.avg):
            x1, x2 = self.dev.capture_both()
            for x in (x1, x2):
                base.check_peak(x)
            p1, p2 = fpga_test.phasor(x1, f), fpga_test.phasor(x2, f)
            ref = p1 if ref_ch == 1 else p2
            u = abs(ref) / ref if abs(ref) > 0 else 1
            q2 = fpga_test.phasor(x2, 2 * f) * u * u
            acc += [p1 * u, p2 * u, q2]
            mags.append((abs(p1), abs(p2), abs(q2)))
            if loop:
                for name, x in (("IN1", x1), ("IN2", x2)):
                    amp, at = worst_line(x, f, SPUR_BAND)
                    if amp > SPUR_STOP:
                        raise StopMeasurement(f"STOP: {amp:.0f}-code line at {at / 1e6:.2f} MHz on {name}"
                                              " (loop oscillation?)")
        mags = np.array(mags)
        if loop and mags[-1, 1] > 2 * mags[0, 1] and mags[-1, 1] > 20:
            raise StopMeasurement(f"STOP: residual grows between captures ({mags[0, 1]:.1f} -> {mags[-1, 1]:.1f} codes)")
        spur, spur_at = worst_line(x2, f)
        acc /= self.args.avg
        return {"in1": acc[0], "in2": acc[1], "in2_2f": acc[2], "in1_abs": float(mags[:, 0].mean()),
                "in2_abs": float(mags[:, 1].mean()), "in2_2f_abs": float(mags[:, 2].mean()),
                "spur_codes": spur, "spur_hz": spur_at, "raw": (x1, x2)}

    def raw(self, key, m):
        self.raws[key] = np.array(m["raw"]).round().astype(np.int16)

    # ---------- steps
    def check(self, freqs):
        a = self.args
        info = {}
        if not a.sim:
            info["fpga_state"] = self.fpga.ssh("cat /sys/class/fpga_manager/fpga0/state")
            info["scpi_service"] = self.fpga.ssh("systemctl is-active redpitaya_scpi || true")
            info["loaded_md5"] = self.fpga.ssh("md5sum /tmp/awc_fpga/*/fpga.bin 2>/dev/null || true")
            if a.bit:
                info["local_md5"] = subprocess.run(["md5sum", a.bit], capture_output=True,
                                                   text=True).stdout.split(" ")[0]
            try:
                rp = base.RedPitaya(a.host, a.port)
                info["scpi_idn"] = rp.query("*IDN?")
                rp.sock.close()
            except OSError as e:
                info["scpi_idn"] = f"no answer on port {a.port}: {e}"
        info["awc_present"] = self.fpga.is_awc()
        if info["awc_present"]:
            info["registers"] = {k: self.fpga.read(k) for k in fpga_test.REG if k != "id"}
        info["scope_calib"] = self.scope_calib()
        for k, v in info.items():
            print(f"  {k:13s} {v}")
        return info

    def scope_calib(self):
        out = {}
        for name, addr in SCOPE_CALIB.items():
            v = self.fpga.read_addr(addr) & 0xFFFF
            out[name] = v / 0x8000 if name.endswith("gain") else v - 0x10000 if v >= 0x8000 else v
        return out

    def dc(self, freqs):
        """Both outputs off. Mode 1 copies the raw IN1 code (with its ADC offset)
        to OUT2, so the IN2 mean moves by (OUT2 -> IN2 gain) * (IN1 offset)."""
        calib = self.scope_calib()
        print(f"scope calibration registers: {calib}")
        rows = {}
        for mode in (0, 1, 0):
            self.fpga.write("mode", mode)
            time.sleep(self.args.settle)
            xs = [self.dev.capture_both() for _ in range(self.args.avg)]
            for x1, x2 in xs:
                base.check_peak(x1)
                base.check_peak(x2)
            m = np.array([[x1.mean(), x2.mean(), x1.std(), x2.std()] for x1, x2 in xs]).mean(axis=0)
            rows[f"mode{mode}" if f"mode{mode}" not in rows else "mode0_again"] = \
                {"in1_mean": m[0], "in2_mean": m[1], "in1_std": m[2], "in2_std": m[3]}
            print(f"  mode {mode}: IN1 mean {m[0]:7.2f}  IN2 mean {m[1]:7.2f}  (std {m[2]:.2f}, {m[3]:.2f}) codes")
        d = rows["mode1"]["in2_mean"] - (rows["mode0"]["in2_mean"] + rows["mode0_again"]["in2_mean"]) / 2
        print(f"IN2 mean, mode 1 minus mode 0: {d:+.2f} codes"
              f" -> IN1 raw offset about {d / Sim.G2:+.1f} codes if OUT2 -> IN2 is {Sim.G2}")
        return {"scope_calib": calib, "means": rows, "in2_shift_mode1": d}

    def paths(self, freqs):
        a = self.args
        self.fpga.write("mode", 0)
        rows = []
        print(f"\nOUT1 {a.amp} V, then OUT2 generator {a.out2_amp} V; canceller silent (mode 0)")
        print("  f [MHz]  IN1/OUT1  IN2/OUT1  IN2/IN1 [dB]   leak IN1/OUT2  IN2/OUT2   |leak|*|MA|")
        for f in freqs:
            row = {"f_hz": f}
            if a.amp > 0:
                self.dev.source(2, f, 0)
                self.dev.source(1, f, a.amp)
                m = self.listen(f, ref_ch=1)
                row.update(a1=m["in1_abs"] / (a.amp * FULL_SCALE), g1=m["in2_abs"] / (a.amp * FULL_SCALE),
                           in2_over_in1=[m["in2"].real / m["in1_abs"], m["in2"].imag / m["in1_abs"]],
                           in2_over_in1_db=float(20 * np.log10(max(abs(m["in2"]), 1e-6) / m["in1_abs"])))
                self.raw(f"{f:.0f}_out1", m)
            if a.out2_amp > 0:
                self.dev.source(1, f, 0)
                self.dev.source(2, f, a.out2_amp)
                m = self.listen(f, ref_ch=2)
                row.update(leak=m["in1_abs"] / (a.out2_amp * FULL_SCALE),
                           s2=m["in2_abs"] / (a.out2_amp * FULL_SCALE),
                           in1_over_in2=[m["in1"].real / m["in2_abs"], m["in1"].imag / m["in2_abs"]])
                self.raw(f"{f:.0f}_out2", m)
            rows.append(row)
            print(f"  {f / 1e6:7.3f}  {row.get('a1', np.nan):8.3f}  {row.get('g1', np.nan):8.3f}"
                  f"  {row.get('in2_over_in1_db', np.nan):12.1f}"
                  f"   {row.get('leak', np.nan):12.4f}  {row.get('s2', np.nan):8.3f}"
                  f"   {row.get('leak', np.nan) * ma_gain(f):10.4f}")
        self.dev.source(1, 0, 0)
        self.dev.source(2, 0, 0)
        return {"rows": rows}

    def path(self, freqs):
        a = self.args
        rows = []
        print(f"\nOUT1 {a.amp} V; mode 0 then mode 1 (IN1 copied to OUT2)")
        print("  f [MHz]  |h|    phase [deg]  IN1 m1/m0   best s_delay  phase error [deg]")
        for f in freqs:
            self.check_high(f, 1)
            self.dev.source(1, f, a.amp)
            self.fpga.write("mode", 0)
            p0 = self.listen(f)
            if p0["in1_abs"] < fpga_test.MIN_LEVEL:
                raise StopMeasurement(f"STOP: IN1 only {p0['in1_abs']:.0f} codes, check the wires")
            self.fpga.write("mode", 1)
            p1 = self.listen(f, loop=True)
            self.fpga.write("mode", 0)
            ratio = p1["in1_abs"] / p0["in1_abs"]
            h = p1["in2"] / p1["in1_abs"] - p0["in2"] / p0["in1_abs"]   # OUT2 part of IN2 per unit of IN1
            s, err = best_s_delay(h, f)
            rows.append({"f_hz": f, "h": [h.real, h.imag], "in1_ratio": ratio, "s_delay_best": s,
                         "phase_error_deg": err})
            print(f"  {f / 1e6:7.3f}  {abs(h):5.3f}  {np.degrees(np.angle(h)):11.1f}  {ratio:9.3f}"
                  f"   {s:12d}  {err:17.1f}")
            if not 0.8 <= ratio <= 1.25:
                raise StopMeasurement(f"STOP: IN1 changed {ratio:.2f}x in mode 1, the leakage loop matters here")
        return {"rows": rows}

    def cancel_point(self, f, off, s_delay, mu_shift, offset, key):
        a = self.args
        self.check_high(f, 2)
        self.fpga.write("mode", 0)
        self.fpga.write("s_delay", s_delay)
        self.fpga.write("mu_shift", mu_shift)
        self.fpga.write("filt_en", a.filt_en)
        self.fpga.write("mode", 2)
        on = self.listen(f, loop=True)
        w0, w1 = self.fpga.read("w0") / 16384, self.fpga.read("w1") / 16384
        self.fpga.write("mode", 0)
        self.raw(key, on)
        dbv = 20 * np.log10(max(abs(on["in2"]), 1e-3) / off["in2_abs"])
        row = {"f_hz": f, "offset_v": offset, "s_delay": s_delay, "mu_shift": mu_shift, "filt_en": a.filt_en,
               "in1_codes": on["in1_abs"], "off_codes": off["in2_abs"], "on_codes": abs(on["in2"]),
               "cancellation_db": float(dbv), "residual_phase_deg": float(np.degrees(np.angle(on["in2"]))),
               "line_2f_on": on["in2_2f_abs"], "line_2f_off": off["in2_2f_abs"], "w0": w0, "w1": w1,
               "spur_codes": on["spur_codes"], "spur_hz": on["spur_hz"]}
        if max(abs(w0), abs(w1)) >= W_STOP:
            raise StopMeasurement(f"STOP: weight {max(abs(w0), abs(w1)):.2f} at the limit (+-8)")
        if dbv > 3:
            raise StopMeasurement(f"STOP: IN2 grew {dbv:+.1f} dB with the canceller on (s_delay or sign wrong?)")
        return row

    def baseline(self, f, offset=0.0):
        self.check_high(f, 2)
        self.dev.source(1, f, self.args.amp, offset)
        self.fpga.write("mode", 0)
        off = self.listen(f)
        if off["in2_abs"] < fpga_test.MIN_LEVEL:
            raise StopMeasurement(f"STOP: IN2 only {off['in2_abs']:.0f} codes, check the wires")
        return off

    HEAD = "  f [MHz]  s_del  off [codes]  on [codes]  canc. [dB]  phase [deg]  2f on   w0      w1"

    @staticmethod
    def show(r, extra=""):
        print(f"  {r['f_hz'] / 1e6:7.3f}  {r['s_delay']:5d}  {r['off_codes']:11.1f}  {r['on_codes']:10.2f}"
              f"  {r['cancellation_db']:10.1f}  {r['residual_phase_deg']:11.0f}  {r['line_2f_on']:5.1f}"
              f"  {r['w0']:6.3f}  {r['w1']:6.3f}{extra}")

    def cancel(self, freqs):
        a = self.args
        rows = []
        print(f"\nOUT1 {a.amp} V, mu_shift {a.mu_shift}, filt_en {a.filt_en}, s_delay {a.s_delay}")
        print(self.HEAD)
        for f in freqs:
            s = self.s_delay_for(f)
            off = self.baseline(f)
            r = self.cancel_point(f, off, s, a.mu_shift, 0.0, f"{f:.0f}")
            rows.append(r)
            self.show(r)
        return {"rows": rows}

    def offset(self, freqs):
        a = self.args
        rows = []
        print(f"\nOUT1 {a.amp} V with a DC offset, mu_shift {a.mu_shift}, filt_en {a.filt_en}")
        for f in freqs:
            s = self.s_delay_for(f)
            off = self.baseline(f)
            print(self.HEAD + "   offset [mV]")
            for v in a.offset_list:
                self.dev.source(1, f, a.amp, v)
                r = self.cancel_point(f, off, s, a.mu_shift, v, f"{f:.0f}_{v * 1e3:+.1f}mV")
                rows.append(r)
                self.show(r, f"   {v * 1e3:+6.1f}")
            best = min((r for r in rows if r["f_hz"] == f), key=lambda r: r["cancellation_db"])
            print(f"  best at {best['offset_v'] * 1e3:+.1f} mV: {best['cancellation_db']:.1f} dB\n")
        return {"rows": rows}

    def mu(self, freqs):
        a = self.args
        rows = []
        print(f"\nOUT1 {a.amp} V, mu_shift {a.mu_list}, filt_en {a.filt_en}")
        for f in freqs:
            s = self.s_delay_for(f)
            off = self.baseline(f)
            print(self.HEAD + "   mu_shift  (2f off {:.1f})".format(off["in2_2f_abs"]))
            for m in a.mu_list:
                r = self.cancel_point(f, off, s, m, 0.0, f"{f:.0f}_mu{m}")
                rows.append(r)
                self.show(r, f"   {m:8d}")
        return {"rows": rows}


# ---------------------------------------------------------------- main

def save(args, result, raws):
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"awc_sweep_{'sim_' if args.sim else ''}{args.step}_{datetime.now():%Y%m%d_%H%M%S}"
    params = {k: v for k, v in vars(args).items() if k not in ("freq_list", "offset_list", "mu_list")}
    data = {"simulated": args.sim, "step": args.step, "params": params,
            "freqs_hz": args.freq_list, **result}
    path = out / f"{stem}.json"
    path.write_text(json.dumps(data, indent=2, default=lambda o: o.tolist()
                               if isinstance(o, np.ndarray) else float(o)))
    if raws:
        np.savez_compressed(out / f"{stem}_raw.npz", **raws)
    return path


def parse_args():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("\n\n", 1)[1])
    ap.add_argument("step", choices=["check", "dc", "paths", "path", "cancel", "offset", "mu"])
    ap.add_argument("--sim", action="store_true", help="run on the board model instead of the board")
    ap.add_argument("--host", default="192.168.1.11", help="board IP address")
    ap.add_argument("--port", type=int, default=5000, help="SCPI port")
    ap.add_argument("--freqs", default="1,3,5", help="MHz: '1,3,5' or 'start:stop:step'")
    ap.add_argument("--allow-high", action="store_true", help="allow tones above 5 MHz")
    ap.add_argument("--amp", type=float, help="OUT1 amplitude in V (default depends on the step)")
    ap.add_argument("--out2-amp", type=float, default=0.1, help="OUT2 generator amplitude in V (paths)")
    ap.add_argument("--offsets", default="-10:4:1", help="OUT1 DC offsets in mV (offset step)")
    ap.add_argument("--mu-shifts", default="6,4,2,0", help="mu_shift values (mu step)")
    ap.add_argument("--s-delay", default="auto", help="loop latency register, or 'auto' = from the path step")
    ap.add_argument("--mu-shift", type=int, default=2, help="adaptation step register")
    ap.add_argument("--filt-en", type=int, choices=(0, 1), default=1, help="5-sample average on IN1")
    ap.add_argument("--avg", type=int, default=4, help="captures averaged per measurement")
    ap.add_argument("--settle", type=float, default=0.1, help="wait after a change in s")
    ap.add_argument("--bit", help="local bitstream, to compare its md5 with the loaded one (check)")
    ap.add_argument("--tag", default="", help="free text stored in the result file")
    ap.add_argument("--out-dir", default=".", help="folder for result files")
    a = ap.parse_args()
    a.amp = DEFAULT_AMP[a.step] if a.amp is None else a.amp
    a.offset_list = parse_list(a.offsets, 1e-3) if a.step == "offset" else [0.0]
    a.mu_list = [int(v) for v in parse_list(a.mu_shifts)] if a.step == "mu" else [a.mu_shift]
    a.freq_list = [fpga_test.coherent(f) for f in parse_list(a.freqs, 1e6)]
    top = F_MAX_GEN if a.step == "paths" else F_MAX_LOOP
    if any(f < F_MIN - 1e4 or f > top + 1e4 for f in a.freq_list):
        ap.error(f"{a.step}: frequencies must be within {F_MIN / 1e6:g}-{top / 1e6:g} MHz")
    if any(f > F_LOW + 1e4 for f in a.freq_list) and not a.allow_high and a.step not in ("check", "dc"):
        ap.error("tones above 5 MHz need --allow-high")
    if a.amp < 0 or a.amp + max(abs(v) for v in a.offset_list) > OUT1_MAX + 1e-9:
        ap.error(f"OUT1: amplitude + |offset| must stay within {OUT1_MAX} V")
    if not 0 <= a.out2_amp <= OUT2_MAX:
        ap.error(f"OUT2 generator: 0-{OUT2_MAX} V")
    if a.step in ("path", "cancel", "offset", "mu") and a.amp <= 0:
        ap.error(f"{a.step} needs an OUT1 tone (--amp above 0)")
    if a.s_delay != "auto" and not (a.s_delay.isdigit() and int(a.s_delay) < 64):
        ap.error("--s-delay: 0-63 or auto")
    if not all(0 <= m < 16 for m in a.mu_list + [a.mu_shift]) or a.avg < 1:
        ap.error("mu_shift 0-15, --avg at least 1")
    return a


def main():
    args = parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("terminated"))
    sim = Sim() if args.sim else None
    fpga = sim or Fpga(args.host)
    dev, steps = None, None
    try:
        if args.step != "check":
            if not fpga.is_awc():
                raise StopMeasurement("STOP: AWC block not found (ID register), load the bitstream first")
            dev = sim or Board(args.host, args.port)
            dev.prepare(args.freq_list[0])
        steps = Steps(dev, fpga, args)
        steps.raws = {}
        result = getattr(steps, args.step)(args.freq_list)
    except StopMeasurement as e:
        print(e)
        return 2
    except (OSError, subprocess.SubprocessError, ScpiError) as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 1
    finally:
        if dev is not None:
            try:
                fpga.write("mode", 0)
            except Exception as e:
                print(f"WARNING: could not switch the canceller off: {e}")
            dev.close()
    if not isinstance(result, dict) or "rows" not in result:
        result = {"rows": [], "info": result}
    print(f"saved: {save(args, result, steps.raws)}" + ("  (SIMULATION)" if args.sim else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
