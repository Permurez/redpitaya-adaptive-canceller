#!/usr/bin/env python3
"""Quick control of the awc_sys registers on the board, without a full
measurement (see awc_fpga_test.py for load/delay/cancel). Uses the same
SSH + /opt/redpitaya/bin/monitor path, so it needs no extra server on
the board.

Usage:
    awc_ctl.py status                print mode, s_delay, mu_shift, filt_en, w0, w1
    awc_ctl.py on                     mode = 2, cancellation running
    awc_ctl.py off                    mode = 0, OUT2 silent
    awc_ctl.py passthrough            mode = 1, latency test (IN1 -> OUT2)
    awc_ctl.py set NAME VALUE         NAME in s_delay, mu_shift, filt_en
"""
import sys

from awc_fpga_test import Fpga, REG

HOST = "192.168.1.11"
MODE = {"off": 0, "passthrough": 1, "on": 2}
SETTABLE = {"s_delay": (0, 63), "mu_shift": (0, 15), "filt_en": (0, 1)}


def status(fpga):
    if not fpga.is_awc():
        print("STOP: AWC block not found (id register), load the bitstream first")
        return 1
    for name in REG:
        v = fpga.read(name)
        print(f"  {name:8s} {v:#x}" if name == "id" else f"  {name:8s} {v}")
    return 0


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 1
    fpga = Fpga(HOST)
    cmd = args[0]
    try:
        if cmd == "status":
            return status(fpga)
        if cmd in MODE:
            fpga.write("mode", MODE[cmd])
            return status(fpga)
        if cmd == "set":
            if len(args) != 3 or args[1] not in SETTABLE:
                print(f"usage: awc_ctl.py set NAME VALUE, NAME in {list(SETTABLE)}")
                return 1
            name, value = args[1], int(args[2])
            lo, hi = SETTABLE[name]
            if not lo <= value <= hi:
                print(f"STOP: {name} must be {lo}-{hi}")
                return 1
            fpga.write(name, value)
            return status(fpga)
        print(__doc__)
        return 1
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
