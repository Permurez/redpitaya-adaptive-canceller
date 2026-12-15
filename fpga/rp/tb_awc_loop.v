// Closed-loop test of awc_sys, set up through its registers only.
// Part 1: s_delay and tap line up to the exact sample (pulse test on awc_lms).
// Part 2: a tone with ADC offsets and noise; the residual is the tone's own
// bin at IN2, so noise and DC do not count.
// The offsets (IN1 +31, IN2 -190 codes) come from a fit to board data; a later
// direct measurement gave about +20 codes for IN1.
`timescale 1ns/1ps
module tb_awc_loop;
    localparam PATH = 15;          // OUT2 -> IN2, plus the OUT2 register = 16 samples
    localparam real PI = 3.14159265358979;

    reg clk = 0, rstn = 0;
    always #4 clk = ~clk;          // 125 MHz

    integer failed = 0;

    // --- Part 1: awc_lms alone ---
    reg lms_rstn = 0;
    reg signed [13:0] pr = 0, pe = 0;
    reg [5:0] p_delay = 19, p_tap = 10;
    wire signed [13:0] p_anti;
    wire signed [17:0] pw0, pw1;
    awc_lms lms (.clk(clk), .rstn(lms_rstn), .enable(1'b1), .ref_in(pr), .err_in(pe),
                 .s_delay(p_delay), .tap(p_tap), .dc_en(1'b0), .mu_shift(4'd0),
                 .anti_out(p_anti), .w0_out(pw0), .w1_out(pw1));

    // One pulse on ref, one on err `lag` clocks later: which weight moved?
    task pulse(input integer lag, output hit0, output hit1);
        integer m;
        begin
            lms_rstn = 0; pr = 0; pe = 0;
            repeat (140) @(negedge clk);
            lms_rstn = 1;
            @(negedge clk);
            for (m = 0; m < 140; m = m + 1) begin
                pr = (m == 0) ? 4000 : 0;
                pe = (m == lag) ? 4000 : 0;
                @(negedge clk);
            end
            hit0 = (pw0 != 0); hit1 = (pw1 != 0);
        end
    endtask

    // A matching pulse is err two clocks after the ref sample leaves s_delay:
    // one for the input register of ref, one for hist[0].
    task alignment(input [5:0] sd, input [5:0] tp);
        integer lag; reg h0, h1;
        begin
            p_delay = sd; p_tap = tp;
            for (lag = 0; lag < 132; lag = lag + 1) begin
                pulse(lag, h0, h1);
                if (h0 !== (lag == sd + 2) || h1 !== (lag == sd + tp + 2)) begin
                    $display("FAIL: s_delay %0d, tap %0d, lag %0d: w0 %b, w1 %b", sd, tp, lag, h0, h1);
                    failed = failed + 1;
                end
            end
        end
    endtask

    // Spacing of the two taps in the output path: force the weights, send a pulse.
    task output_taps(input [5:0] tp);
        integer m, t0, t1;
        begin
            p_tap = tp; t0 = -1; t1 = -1; pe = 0; pr = 0;
            lms_rstn = 1;
            force lms.w0 = 32'sh1000_0000;   // 1.0
            force lms.w1 = 32'sh0800_0000;   // 0.5
            repeat (140) @(negedge clk);
            for (m = 0; m < 80; m = m + 1) begin
                pr = (m == 0) ? 2000 : 0;
                @(negedge clk);
                if (p_anti == 2000) t0 = m;
                if (p_anti == 1000) t1 = m;
            end
            release lms.w0; release lms.w1;
            if (t0 < 0 || t1 - t0 != tp) begin
                $display("FAIL: output taps %0d and %0d, expected %0d apart", t0, t1, tp);
                failed = failed + 1;
            end
        end
    endtask

    // --- Part 2: the whole block ---
    reg signed [13:0] a = 0, b = 0;
    wire signed [13:0] out_a, out_b;
    reg [31:0] addr = 0, wdata = 0;
    reg wen = 0;
    awc_sys dut (.clk_i(clk), .rstn_i(rstn), .dat_a_i(a), .dat_b_i(b), .dat_a_o(out_a), .dat_b_o(out_b),
                 .sys_addr(addr), .sys_wdata(wdata), .sys_wen(wen), .sys_ren(1'b0),
                 .sys_rdata(), .sys_err(), .sys_ack());

    task write(input [31:0] ad, input [31:0] d);
        begin
            @(negedge clk); addr = ad; wdata = d; wen = 1;
            @(negedge clk); wen = 0;
        end
    endtask

    function signed [13:0] adc(input real v);
        if (v > 8191)       adc = 8191;
        else if (v < -8192) adc = -8192;
        else                adc = $rtoi(v + (v < 0 ? -0.5 : 0.5));
    endfunction

    integer line [0:PATH];
    integer k, seed = 1, peak;
    real mean_ref, mean_err;       // what is left of the offsets inside the LMS, codes
    real leak = 0;                 // OUT2 -> IN1 echo, see the mode 1 test
    real phase = 0;

    // Run the tone; return the residual relative to the canceller being off.
    task tone(input real hz, input real volts, input integer dc1, input integer dc2,
              input integer samples, output real db);
        integer m; real d, si, co;
        begin
            si = 0; co = 0; peak = 0; mean_ref = 0; mean_err = 0;
            for (m = 0; m < samples; m = m + 1) begin
                @(negedge clk);
                for (k = PATH; k > 0; k = k - 1) line[k] = line[k-1];
                line[0] = out_b;
                if (out_b > peak) peak = out_b;
                if (-out_b > peak) peak = -out_b;
                phase = phase + 2 * PI * hz / 125.0e6;
                d = volts * 8192 * $sin(phase);
                a = adc(d + dc1 + leak * line[4] + $dist_normal(seed, 0, 4));
                b = adc(0.5 * d + 0.5 * line[PATH] + dc2 + $dist_normal(seed, 0, 4));
                if (m >= samples - 12500) begin      // 100 us, whole periods
                    si = si + b * $sin(phase); co = co + b * $cos(phase);
                    mean_ref = mean_ref + dut.i_lms.ref_ac / 12500.0;
                    mean_err = mean_err + dut.i_lms.err_ac / 12500.0;
                end
            end
            db = 20 * $log10(2 * $sqrt(si * si + co * co) / 12500 / (0.5 * volts * 8192) + 1e-9);
        end
    endtask

    task restart;
        begin
            rstn = 0; a = 0; b = 0;
            for (k = 0; k <= PATH; k = k + 1) line[k] = 0;
            repeat (200) @(negedge clk);
            rstn = 1;
        end
    endtask

    task expect_db(input [8*44-1:0] what, input real db, input real lo, input real hi);
        begin
            $display("  %0s: %0.1f dB", what, db);
            if (!(db >= lo && db <= hi)) begin
                $display("FAIL: expected %0.0f to %0.0f dB", lo, hi); failed = failed + 1;
            end
        end
    endtask

    // Both blockers must work: either one alone already fixes most of the residual.
    task check_means;
        if (mean_ref > 1 || mean_ref < -1 || mean_err > 1 || mean_err < -1) begin
            $display("FAIL: DC left inside the LMS: ref %0.2f, err %0.2f codes", mean_ref, mean_err);
            failed = failed + 1;
        end
    endtask

    real off_db, on_db, db;
    initial begin
        alignment(19, 10);
        alignment(0, 1);
        alignment(63, 63);
        output_taps(1); output_taps(10); output_taps(63);

        // Reset values alone (s_delay 19, tap 10, dc_en 1): silent, then mode 2.
        restart;
        tone(3.0e6, 0.3, 31, -190, 20000, db);
        expect_db("3 MHz, after reset, canceller off", db, -0.5, 0.5);
        if (peak != 0) begin $display("FAIL: OUT2 not silent after reset"); failed = failed + 1; end
        write(32'h00, 2);
        tone(3.0e6, 0.3, 31, -190, 40000, db);
        expect_db("3 MHz, offsets, reset values", db, -200, -60);
        write(32'h20, 0);
        tone(3.0e6, 0.3, 31, -190, 40000, off_db);
        expect_db("3 MHz, offsets, dc_en 0", off_db, -52, -38);
        write(32'h20, 1);
        tone(3.0e6, 0.3, 31, -190, 40000, on_db);
        expect_db("3 MHz, offsets, dc_en 1", on_db, -200, -60);

        tone(1.0e6, 0.3, 31, -190, 100000, db);
        expect_db("1 MHz, offsets, dc_en 1", db, -200, -60);
        tone(5.0e6, 0.3, 31, -190, 40000, db);
        expect_db("5 MHz, offsets, dc_en 1", db, -200, -60);
        tone(3.0e6, 0.3, 1230, -190, 60000, db);
        expect_db("3 MHz, IN1 offset 0.15 V, dc_en 1", db, -200, -60);
        check_means;
        tone(3.0e6, 0.3, 0, 600, 60000, db);
        expect_db("3 MHz, IN2 offset only, dc_en 1", db, -200, -60);
        check_means;

        // 6.25 MHz: tap 10 is half a period, so the two weights cannot set the phase.
        restart;
        write(32'h00, 2);
        tone(6.25e6, 0.3, 31, -190, 40000, db);
        expect_db("6.25 MHz, tap 10 (singular)", db, -25, 20);
        write(32'h00, 0); write(32'h1C, 5); write(32'h00, 2);
        tone(6.25e6, 0.3, 31, -190, 40000, db);
        expect_db("6.25 MHz, tap 5", db, -200, -60);

        // OUT2 -> IN1 leakage of 1.05 with a delay of 5 samples plus the mode 1
        // register: the raw mode 1 loop rings up, the filtered one stays quiet.
        // (A flat echo is a worst case; on the board it peaks near 24 MHz at 0.9.)
        restart;
        leak = -1.05;
        write(32'h00, 1);
        tone(1.0e6, 0.02, 0, 0, 20000, db);
        $display("  mode 1 with leakage, filter on: OUT2 peak %0d codes", peak);
        if (peak > 2000) begin $display("FAIL: filtered mode 1 rings"); failed = failed + 1; end
        write(32'h24, 0);
        tone(1.0e6, 0.02, 0, 0, 20000, db);
        $display("  mode 1 with leakage, filter off: OUT2 peak %0d codes", peak);
        if (peak != 4096) begin $display("FAIL: raw mode 1 was expected to ring up to the limit"); failed = failed + 1; end
        leak = 0;
        restart;
        write(32'h00, 2);

        // Output limit in mode 2: the disturbance needs more than 0.5 V.
        write(32'h1C, 10);
        tone(3.0e6, 0.9, 0, 0, 20000, db);
        $display("  3 MHz, 0.9 V: OUT2 peak %0d codes", peak);
        if (peak != 4096) begin $display("FAIL: expected a peak of 4096"); failed = failed + 1; end

        if (failed == 0) $display("RESULT: PASS"); else $display("RESULT: FAIL (%0d)", failed);
        $finish;
    end
endmodule
