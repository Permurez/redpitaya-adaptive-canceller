#!/usr/bin/env python3
"""Plot the CSV written by tb_awc_lms.v:  plot_sim.py awc_lms.csv"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

SEGMENT_US = 400
LABELS = ["3 MHz", "half amplitude", "phase +90°", "1 MHz", "5 MHz", "2.0→2.2 MHz", "off (control)"]

path = Path(sys.argv[1])
t, db = np.loadtxt(path, delimiter=",", skiprows=1, unpack=True)
fig, ax = plt.subplots(figsize=(11, 4.5))
ax.plot(t, db, lw=1)
ax.axhline(-25, color="gray", ls="--", lw=1, label="target -25 dB")
for i, label in enumerate(LABELS):
    ax.axvline(i * SEGMENT_US, color="gray", lw=0.5)
    ax.text((i + 0.5) * SEGMENT_US, 12, label, ha="center", fontsize=9)
ax.set(xlabel="Time [µs]", ylabel="Residual vs disturbance [dB]", ylim=(-50, 16),
       xlim=(0, len(LABELS) * SEGMENT_US), title="Simulation: the tone changes every 400 µs")
ax.grid(alpha=0.4)
ax.legend(loc="lower left")
fig.tight_layout()
fig.savefig(path.with_suffix(".png"), dpi=130)
