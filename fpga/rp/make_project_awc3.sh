#!/bin/bash
# Create prj/awc3 in a RedPitaya-FPGA checkout: like make_project.sh, but with
# the multi-tone canceller (awc3_sys, awc_fir_lms) instead of awc_sys.
# Usage: make_project_awc3.sh <path to RedPitaya-FPGA>
set -euo pipefail
RP=$(realpath "${1:?path to RedPitaya-FPGA}")
HERE=$(dirname "$(realpath "$0")")
"$HERE/make_project.sh" "$RP" awc3
cp "$HERE/../awc_fir_lms.v" "$HERE/awc3_sys.v" "$RP/prj/awc3/rtl/"
sed -i 's/^awc_sys i_pid (/awc3_sys i_pid (/' "$RP/prj/awc3/rtl/red_pitaya_top.sv"
grep -n '^awc3_sys i_pid (' "$RP/prj/awc3/rtl/red_pitaya_top.sv"
