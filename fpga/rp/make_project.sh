#!/bin/bash
# Create prj/awc in a RedPitaya-FPGA checkout: a copy of v0.94 with
# red_pitaya_pid replaced by awc_sys. The original v0.94 stays untouched.
# Usage: make_project.sh <path to RedPitaya-FPGA>
set -euo pipefail
RP=$(realpath "${1:?path to RedPitaya-FPGA}")
HERE=$(dirname "$(realpath "$0")")
DST=$RP/prj/awc

rm -rf "$DST"
mkdir "$DST"
for d in "$RP"/prj/v0.94/*; do
    case $(basename "$d") in build|out|sdk|.Xil|sim) ;; *) cp -r "$d" "$DST/" ;; esac
done
cp "$HERE/../awc_lms.v" "$HERE/awc_sys.v" "$DST/rtl/"

TOP=$DST/rtl/red_pitaya_top.sv
[ "$(grep -c '^red_pitaya_pid i_pid (' "$TOP")" = 1 ] || { echo "STOP: PID instance not found once in $TOP"; exit 1; }
sed -i 's/^red_pitaya_pid i_pid (/awc_sys i_pid (/' "$TOP"
echo "created $DST"
echo "build: cd $RP && make prj/awc/out/red_pitaya.bin PRJ=awc MODEL=Z10"
