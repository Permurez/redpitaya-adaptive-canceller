#!/bin/bash
# Create prj/awc (or prj/NAME) in a RedPitaya-FPGA checkout: a copy of v0.94 with
# red_pitaya_pid replaced by awc_sys. The original v0.94 stays untouched.
# Usage: make_project.sh <path to RedPitaya-FPGA> [NAME]
set -euo pipefail
RP=$(realpath "${1:?path to RedPitaya-FPGA}")
HERE=$(dirname "$(realpath "$0")")
NAME=${2:-awc}
[[ $NAME =~ ^awc[A-Za-z0-9_]*$ ]] || { echo "STOP: NAME must start with awc"; exit 1; }
DST=$RP/prj/$NAME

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
echo "build: cd $RP && make prj/$NAME/out/red_pitaya.bin PRJ=$NAME MODEL=Z10"
