// Test bench: simulated wires, ADC noise and a tone that keeps changing.
// Options: +sdelay=N (default 34), +mu=N (default 2), +tap=N (default 10), +dc=0|1 (default 0), +csv=FILE
`timescale 1ns/1ps
module tb_awc_lms;
    localparam PATH = 31;         // OUT2 -> IN2 latency, 250 ns measured on the board
    localparam SEG = 50000;       // samples per segment, 400 us
    localparam NSEG = 7;
    localparam BLOCK = 500;       // samples per CSV line, 4 us
    localparam real PI = 3.14159265358979;

    reg clk = 0, rstn = 0, enable = 1;
    reg signed [13:0] ref_in = 0, err_in = 0;
    reg [5:0] s_delay = PATH + 3; // plus three pipeline stages
    reg [5:0] tap = 10;
    reg dc_en = 0;
    reg [3:0] mu_shift = 2;
    wire signed [13:0] anti_out;
    always #4 clk = ~clk;         // 125 MHz

    awc_lms dut (.clk(clk), .rstn(rstn), .enable(enable), .ref_in(ref_in), .err_in(err_in),
                 .s_delay(s_delay), .tap(tap), .dc_en(dc_en), .mu_shift(mu_shift), .anti_out(anti_out));

    real f0 [0:NSEG-1], f1 [0:NSEG-1], amp [0:NSEG-1], jump [0:NSEG-1];
    reg [8*28-1:0] name [0:NSEG-1];
    integer anti_line [0:PATH];
    integer seg, n, k, seed, csv, settled, failed;
    real phase, f, d, a, e, block_pow, tail_pow, ref_pow, db;
    reg [8*200-1:0] csv_name;

    function signed [13:0] adc(input real v);
        if (v > 8191)       adc = 8191;
        else if (v < -8192) adc = -8192;
        else                adc = $rtoi(v + (v < 0 ? -0.5 : 0.5));
    endfunction

    task segment(input integer i, input [8*28-1:0] label, input real from_hz, input real to_hz,
                 input real volts, input real jump_deg);
        begin
            name[i] = label; f0[i] = from_hz; f1[i] = to_hz;
            amp[i] = volts * 8192; jump[i] = jump_deg * PI / 180;
        end
    endtask

    initial begin
        segment(0, "start, 3 MHz",          3.0e6, 3.0e6, 0.30,  0);
        segment(1, "amplitude halved",      3.0e6, 3.0e6, 0.15,  0);
        segment(2, "louder, phase +90 deg", 3.0e6, 3.0e6, 0.30, 90);
        segment(3, "jump to 1 MHz",         1.0e6, 1.0e6, 0.30,  0);
        segment(4, "jump to 5 MHz",         5.0e6, 5.0e6, 0.30,  0);
        segment(5, "sweep 2.0 -> 2.2 MHz",  2.0e6, 2.2e6, 0.30,  0);
        segment(6, "control: switched off", 3.0e6, 3.0e6, 0.30,  0);
        if ($value$plusargs("sdelay=%d", s_delay)) ;
        if ($value$plusargs("mu=%d", mu_shift)) ;
        if ($value$plusargs("tap=%d", tap)) ;
        if ($value$plusargs("dc=%d", dc_en)) ;
        csv = 0;
        if ($value$plusargs("csv=%s", csv_name)) begin
            csv = $fopen(csv_name, "w");
            $fdisplay(csv, "time_us,residual_db");
        end

        seed = 1; phase = 0; failed = 0;
        for (k = 0; k <= PATH; k = k + 1) anti_line[k] = 0;
        repeat (200) @(negedge clk);   // fill the history with zeros
        rstn = 1;

        $display("  segment                        residual [dB]   below -25 dB after [us]");
        for (seg = 0; seg < NSEG; seg = seg + 1) begin
            enable = (seg != NSEG - 1);
            phase = phase + jump[seg];
            ref_pow = (0.5 * amp[seg]) * (0.5 * amp[seg]) / 2;
            block_pow = 0; tail_pow = 0; settled = -1;
            for (n = 0; n < SEG; n = n + 1) begin
                @(negedge clk);
                for (k = PATH; k > 0; k = k - 1) anti_line[k] = anti_line[k-1];
                anti_line[0] = anti_out;
                f = f0[seg] + (f1[seg] - f0[seg]) * n / SEG;
                phase = phase + 2 * PI * f / 125.0e6;
                d = amp[seg] * $sin(phase);
                a = anti_line[PATH];
                e = 0.5 * d + 0.5 * a;                                  // node N
                err_in = adc(e + $dist_normal(seed, 0, 4));
                ref_in = adc(0.95 * d + 0.02 * a + $dist_normal(seed, 0, 4));

                e = err_in;
                block_pow = block_pow + e * e;
                if (n >= SEG - 10000) tail_pow = tail_pow + e * e;
                if (n % BLOCK == BLOCK - 1) begin
                    db = 10 * $log10(block_pow / BLOCK / ref_pow + 1e-12);
                    if (db < -25 && settled < 0) settled = (n + 1) / 125;
                    if (csv) $fdisplay(csv, "%0.1f,%0.2f", (seg * SEG + n + 1) / 125.0, db);
                    block_pow = 0;
                end
            end
            db = 10 * $log10(tail_pow / 10000 / ref_pow + 1e-12);
            if (settled >= 0) $display("  %0s: %0.1f dB, %0d us", name[seg], db, settled);
            else              $display("  %0s: %0.1f dB, never", name[seg], db);
            if (seg < NSEG - 1 && !(db < -25)) failed = failed + 1;
            if (seg == NSEG - 1 && !(db > -1 && db < 1)) failed = failed + 1;
        end
        if (failed == 0) $display("RESULT: PASS"); else $display("RESULT: FAIL (%0d segments)", failed);
        if (csv) $fclose(csv);
        $finish;
    end
endmodule
