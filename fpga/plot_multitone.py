#!/usr/bin/env python3
"""Compare two result files of awc3_multitone.py (AWC2 and AWC3), same signals.
Usage: plot_multitone.py OLD.json NEW.json OUT.png
Prints a table; the bars are the drop of everything in 0.5-6 MHz on IN2."""
import json
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

NAMES = {"one": "1 tone\n3", "two": "2 tones\n2, 5", "two_b": "2 tones\n1.3, 3.7",
         "three": "3 tones\n1.3, 2.9, 4.6", "five": "5 tones\n1 to 4.6", "close": "2 close\n3, 3.5",
         "noise": "noise\n3 ±0.05", "noise_tones": "noise\n+ 2 tones"}

old, new = (json.load(open(p)) for p in sys.argv[1:3])
rows = [{r["case"]: r for r in reversed(d["rows"])} for d in (old, new)]   # first run of a repeated case
cases = [c for c in NAMES if c in rows[0] and c in rows[1]]
print("| Signal [MHz] | Old 0.5-6 MHz | New 0.5-6 MHz | Old all IN2 | New all IN2 | New, each tone |\n|---|---|---|---|---|---|")
for c in cases:
    a, b = rows[0][c], rows[1][c]
    print(f"| {NAMES[c].replace(chr(10), ': ')} | {a['band_db']:.1f} | {b['band_db']:.1f} | {a['whole_in2_db']:.1f} |"
          f" {b['whole_in2_db']:.1f} | {' / '.join(f'{v:.0f}' for v in b['tone_db']) or '-'} |")

fig, ax = plt.subplots(figsize=(10, 4.8), facecolor="#ffffff")
ax.set_facecolor("#ffffff")
for i, (color, d) in enumerate((("#257de0", old), ("#f47230", new))):
    v = [max(0, -rows[i][c]["band_db"]) for c in cases]
    x = [k + (i - 0.5) * 0.38 for k in range(len(cases))]
    n = {"AWC2": 2, "AWC3": 16}[d["block"]]
    ax.bar(x, v, 0.35, color=color, label=f"{d['block']}, {n} weights")
    for p, q in zip(x, v):
        ax.text(p, q + 0.8, f"{q:.0f}", ha="center", color="#666666", fontsize=9)
ax.set_xticks(range(len(cases)), [NAMES[c] for c in cases])
ax.set_ylabel("Signal removed at IN2, 0.5-6 MHz [dB]")
ax.set_xlabel("Signal, frequencies in MHz")
kind = "SIMULATION" if old["simulated"] or new["simulated"] else "measured on the board"
ax.set_title(f"Several waves at once, {kind} (taller is better)", loc="left")
ax.grid(axis="y", color="#e4e3df", lw=0.8)
ax.set_axisbelow(True)
for s in ("top", "right", "left"):
    ax.spines[s].set_visible(False)
ax.legend(frameon=False, loc="upper right")
fig.tight_layout()
fig.savefig(sys.argv[3], dpi=140)
