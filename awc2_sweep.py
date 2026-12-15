#!/usr/bin/env python3
"""awc_sweep.py for the AWC2 bitstream (DC blocker, tap register).

Usage:
  python3 awc2_sweep.py load FILE.bin
  python3 awc2_sweep.py STEP [--dc-en 0|1] [--tap N] [awc_sweep.py options]

STEP is check, dc, paths, cancel, offset or mu. All limits and stops of
awc_sweep.py apply. The path step is refused: in mode 1 AWC2 filters IN1,
which adds 5 samples that awc_sweep.py does not know about.
--sim checks the script only, its model has no DC blocker.
"""
import argparse
import sys

import awc_fpga_test as fpga_test
import awc_sweep

AWC2_ID = 0x41574332
fpga_test.AWC_ID = AWC2_ID
fpga_test.REG.update(tap=0x1C, dc_en=0x20, filt_m1=0x24)


def set_reg(fpga, name, value):
    fpga.write(name, value)
    if fpga.read(name) != value:
        raise awc_sweep.ScpiError(f"register {name} did not take {value}")


def load(host, path):
    fpga = awc_sweep.Fpga(host)
    print(f"loaded {path}, md5 on board {fpga.load(path)}")
    if not fpga.is_awc():
        print("STOP: the loaded block is not AWC2")
        return 2
    for name in fpga_test.REG:
        print(f"  {name:8s} {fpga.read(name):#x}")
    return 0


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--dc-en", type=int, choices=(0, 1), default=1)
    ap.add_argument("--tap", type=int, default=10)
    ap.add_argument("--host", default="192.168.1.11")
    own, rest = ap.parse_known_args()
    if not rest or rest[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if rest[0] == "load":
        return load(own.host, rest[1])
    if rest[0] == "path":
        print("STOP: the path step does not support AWC2 yet")
        return 2
    if not 1 <= own.tap <= 63:
        ap.error("--tap: 1-63")

    sys.argv = [sys.argv[0], *rest, "--host", own.host]
    if "--tag" not in rest:
        sys.argv += ["--tag", f"awc2_dc{own.dc_en}_tap{own.tap}"]
    awc_sweep.TAP = own.tap              # the phase check and the model use it
    args = awc_sweep.parse_args()        # refuse bad options before touching the board
    if args.sim:
        # The model has no such registers.
        for name in ("tap", "dc_en", "filt_m1"):
            del fpga_test.REG[name]
    elif args.step != "check":
        fpga = awc_sweep.Fpga(own.host)
        if not fpga.is_awc():
            print("STOP: AWC2 block not found (ID register), load the bitstream first")
            return 2
        set_reg(fpga, "mode", 0)
        set_reg(fpga, "tap", own.tap)
        set_reg(fpga, "dc_en", own.dc_en)
        print(f"AWC2: dc_en {own.dc_en}, tap {own.tap}")
    return awc_sweep.main()


if __name__ == "__main__":
    sys.exit(main())
