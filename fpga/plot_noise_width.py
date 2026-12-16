#!/usr/bin/env python3
"""Cancellation against noise width. Usage: plot_noise_width.py RUN.json OUT.png
The limit line is the Wiener optimum for 16 weights, tap 8 and 18 samples of delay."""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import awc3_multitone as m


def limit(width):
    x = m.waveform([], (3.0, width / 2)) * 0.3 * 8192
    r = np.fft.ifft(np.abs(np.fft.fft(x)) ** 2).real / m.N
    lag = np.arange(16) * 8
    a, b = r[np.abs(lag[:, None] - lag)] + 5 * np.eye(16), r[lag + 18]
    return -10 * np.log10(1 - b @ np.linalg.solve(a, b) / r[0])


rows = [r for r in json.load(open(sys.argv[1]))["rows"] if r["kind"] != "shape"]
w = [r["kind"] for r in rows]
fig, ax = plt.subplots(figsize=(8, 4.8))
ax.plot(w, [limit(v) for v in w], color="#f47230", lw=2, marker="s", ms=6, label="best possible for this filter (calculated)")
ax.plot(w, [-r["band_db"] for r in rows], color="#257de0", lw=2, marker="o", ms=8, label="measured on the board")
for v, r in zip(w, rows):
    ax.annotate(f"{-r['band_db']:.0f}", (v, -r["band_db"]), xytext=(0, -17), textcoords="offset points", ha="center", color="#666666")
ax.axvspan(1.5, 5, color="#efefef", zorder=0)
ax.text(2.75, 57, "no stability margin", ha="center", color="#666666")
ax.set_xscale("log")
ax.set_xticks(w, [f"{v:g}" for v in w])
ax.minorticks_off()
ax.set(xlim=(0.04, 5), ylim=(0, 61), xlabel="Noise width [MHz], centred at 3 MHz", ylabel="Signal removed at IN2, 0.5-6 MHz [dB]")
ax.set_title("The wider the noise, the less can be cancelled", loc="left")
ax.grid(axis="y", color="#e4e3df", lw=0.8)
for s in ("top", "right"):
    ax.spines[s].set_visible(False)
ax.legend(frameon=False, loc="lower left")
fig.tight_layout()
fig.savefig(sys.argv[2], dpi=140)
