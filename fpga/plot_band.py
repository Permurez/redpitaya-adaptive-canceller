#!/usr/bin/env python3
"""Plot cancellation vs frequency for two FPGA builds.

Usage: python3 plot_band.py before.json after.json out.png
(files written by the "cancel" step of awc_sweep.py and awc2_sweep.py)
"""
import json
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from plot_board import BLUE, INK, INK2, style

GRAY = "#8a8a8a"


def points(path):
    rows = json.load(open(path))["rows"]
    return [r["f_hz"] / 1e6 for r in rows], [r["cancellation_db"] for r in rows]


def main(before, after, out):
    fig, ax = plt.subplots(figsize=(9, 4.6))
    for k in (6.25, 12.5):
        ax.axvspan(k - 0.6, k + 0.6, color="#eeeeee", lw=0)
        ax.text(k, -3, "not usable\nwith tap 10", ha="center", va="top", fontsize=8, color=INK2)
    ax.axhspan(-120, -76, color=BLUE, alpha=0.07, lw=0)
    ax.text(18.3, -117, "tone at or near the measurement floor", ha="right", fontsize=8, color=INK2)
    ax.plot(*points(before), "o", color=GRAY, ms=6)
    ax.plot(*points(after), "o", color=BLUE, ms=6)
    ax.text(9.6, -37, "without DC blocker", color=GRAY, fontsize=10, ha="center")
    ax.text(9.6, -72, "with DC blocker", color=BLUE, fontsize=10, ha="center")
    ax.set(xlabel="Tone frequency [MHz]", ylabel="Tone on IN2, block on vs off [dB]", xlim=(0, 18.5), ylim=(-120, 0))
    ax.set_title("On-board cancellation, one tone at a time (2026-12-15)", color=INK, fontsize=11, loc="left")
    style(ax)
    fig.tight_layout()
    fig.savefig(out, dpi=130)


if __name__ == "__main__":
    main(*sys.argv[1:4])
