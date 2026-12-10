#!/usr/bin/env python3
"""Plot the first on-board FPGA results: loop latency and cancellation.

Usage: python3 plot_board.py delay.json cancel.json out.png
(files written by awc_fpga_test.py, steps "delay" and "cancel")
"""
import json
import sys

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

BLUE, INK, INK2, GRID = "#257de0", "#191919", "#666666", "#e6e6e6"


def style(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=9)
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)


def main(delay_path, cancel_path, out):
    d = json.load(open(delay_path))
    c = json.load(open(cancel_path))
    f = np.array([r["f_hz"] for r in d["rows"]]) / 1e6
    phase = np.degrees(np.unwrap([np.angle(complex(*r["h"])) for r in d["rows"]]))
    fit = np.polyfit(f, phase, 1)

    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 4))
    a1.plot(f, np.polyval(fit, f), color=BLUE, lw=2, alpha=0.5)
    a1.plot(f, phase, "o", color=BLUE, ms=7, mec="white", mew=2)
    a1.set(xlabel="Frequency [MHz]", ylabel="Phase OUT2 → IN2 [deg]")
    a1.set_title(f"Loop latency {d['latency_ns']:.1f} ns = {d['latency_samples']:.1f} samples",
                 color=INK, fontsize=11, loc="left")
    style(a1)

    fc = [r["f_hz"] / 1e6 for r in c["rows"]]
    db = [r["cancellation_db"] for r in c["rows"]]
    labels = [f"{round(v * 2) / 2:g} MHz" for v in fc]  # round to 0.5 MHz, keep .5 visible
    bars = a2.bar(labels, db, color=BLUE, width=0.55)
    for b, v in zip(bars, db):
        a2.text(b.get_x() + b.get_width() / 2, v - 1.5, f"{v:.1f} dB", ha="center", va="top",
                color=INK, fontsize=9)
    a2.axhline(0, color=INK2, lw=0.8)
    a2.set_ylim(min(db) - 8, 0)
    a2.set(ylabel="Tone on IN2, block on vs off [dB]")
    a2.set_title(f"Cancellation in the FPGA (s_delay {c['params']['s_delay']})",
                 color=INK, fontsize=11, loc="left")
    style(a2)

    fig.tight_layout()
    fig.savefig(out, dpi=130)


if __name__ == "__main__":
    main(*sys.argv[1:4])
