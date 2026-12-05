# Out-of-context build of awc_lms for the STEMlab 125-14 (Zynq 7010, 125 MHz).
set here [file dirname [file normalize [info script]]]
read_verilog $here/awc_lms.v
synth_design -top awc_lms -part xc7z010clg400-1 -mode out_of_context
create_clock -name clk -period 8.000 [get_ports clk]
opt_design
place_design
route_design
report_utilization -file utilization.rpt
report_timing_summary -file timing_summary.rpt
report_timing -max_paths 3 -file timing_paths.rpt
puts "WNS [get_property SLACK [get_timing_paths -setup]] ns, WHS [get_property SLACK [get_timing_paths -hold]] ns"
