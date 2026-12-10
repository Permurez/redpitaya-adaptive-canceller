#!/usr/bin/env python3
"""Records a before/after demo video of the AWC canceller, straight from
SCPI captures - no external oscilloscope and no GUI needed.

Red Pitaya's own browser oscilloscope would work, but opening it loads its
own FPGA bitstream and removes ours (see wiedza.md). This reads IN1/IN2 the
same way the other scripts here do. It runs the block off for a while, then
switches it on, and renders both traces plus a text label into a video.

Usage:
    python3 awc_demo.py --freq 3e6 --out results/2026-12-10/demo_3mhz.mp4
    python3 awc_demo.py --freq 3e6 --out demo.gif --sim    # no board needed
"""
import argparse
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.animation as animation
import matplotlib.pyplot as plt
import numpy as np

import awc_wired_proto as base
from awc_fpga_test import Board, Fpga, Simulator, coherent
from awc_wired_proto import FS, N


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="192.168.1.11", help="board IP address")
    ap.add_argument("--port", type=int, default=5000, help="SCPI port")
    ap.add_argument("--freq", type=float, default=3e6, help="tone frequency in Hz, 1-5 MHz")
    ap.add_argument("--off-s", type=float, default=5, help="seconds with the block off, at the start")
    ap.add_argument("--on-s", type=float, default=8, help="seconds with the block on, after that")
    ap.add_argument("--s-delay", type=int, default=19, help="loop latency register (measured 2026-12-09)")
    ap.add_argument("--mu-shift", type=int, default=2, help="adaptation step register")
    ap.add_argument("--ylim", type=float, default=2000, help="fixed y-axis range, in ADC codes")
    ap.add_argument("--fps", type=float, default=8, help="captures per second in the video")
    ap.add_argument("--out", default="awc_demo.mp4", help="output file, .mp4 or .gif")
    ap.add_argument("--sim", action="store_true", help="run without the board")
    args = ap.parse_args()
    f = coherent(args.freq)

    fpga = Simulator() if args.sim else Fpga(args.host)
    dev = fpga if args.sim else Board(args.host, args.port)
    if not fpga.is_awc():
        print("STOP: AWC block not found (id register), load the bitstream first")
        return 1

    dev.prepare(f)
    fpga.write("mode", 0)
    fpga.write("s_delay", args.s_delay)
    fpga.write("mu_shift", args.mu_shift)

    t = np.arange(N) / FS * 1e6  # microseconds, one capture is about 131 us
    on_at = args.off_s
    total = args.off_s + args.on_s
    period = 1 / args.fps

    frames = []
    switched = False
    stopped = None
    t0 = time.monotonic()
    print(f"recording {total:.0f} s at {args.fps:.1f} fps, switching on at {on_at:.0f} s")
    try:
        while True:
            elapsed = time.monotonic() - t0
            if elapsed >= total:
                break
            if not switched and elapsed >= on_at:
                fpga.write("mode", 2)
                switched = True
                print(f"  {elapsed:4.1f} s: block ON")
            x1, x2 = dev.capture_both()
            base.check_peak(x1)
            base.check_peak(x2)
            frames.append((elapsed, switched, x1, x2))
            time.sleep(max(0, period - (time.monotonic() - t0 - elapsed)))
    except base.StopMeasurement as e:
        stopped = str(e)
        print(stopped)
    finally:
        fpga.write("mode", 0)

    if not frames:
        print("nothing captured, not writing a video")
        return 1
    print(f"captured {len(frames)} frames" + (f", stopped early ({stopped})" if stopped else ""))

    fig, (a1, a2) = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
    line1, = a1.plot(t, frames[0][2], lw=0.8, color="tab:blue")
    line2, = a2.plot(t, frames[0][3], lw=0.8, color="tab:red")
    a1.set(ylabel="IN1, reference [codes]", ylim=(-args.ylim, args.ylim))
    a2.set(ylabel="IN2, residual [codes]", xlabel="Time [µs]", ylim=(-args.ylim, args.ylim))
    title = a1.set_title("", loc="left", fontsize=11)
    for ax in (a1, a2):
        ax.grid(True, lw=0.5, alpha=0.4)
    fig.tight_layout()

    def update(i):
        elapsed, on, x1, x2 = frames[i]
        line1.set_ydata(x1)
        line2.set_ydata(x2)
        state = "ON, cancelling" if on else "OFF"
        title.set_text(f"AWC, {f / 1e6:.3f} MHz, t={elapsed:4.1f} s - block {state}")
        return line1, line2, title

    ani = animation.FuncAnimation(fig, update, frames=len(frames), blit=True)
    writer = "pillow" if args.out.endswith(".gif") else "ffmpeg"
    # Real SCPI captures are slower than --fps allows, so encode at the rate
    # actually achieved, otherwise the video would play back much too fast.
    span = frames[-1][0] - frames[0][0]
    real_fps = (len(frames) - 1) / span if span > 0 else args.fps
    print(f"encoding at {real_fps:.2f} fps (target was {args.fps:.1f})")
    ani.save(args.out, writer=writer, fps=real_fps)
    print(f"saved: {args.out}")
    return 0 if not stopped else 2


if __name__ == "__main__":
    raise SystemExit(main())
