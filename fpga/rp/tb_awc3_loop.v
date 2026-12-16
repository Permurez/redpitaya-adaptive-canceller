// Closed-loop test of the multi-tone canceller (awc3_sys), next to the
// two-weight one (awc_sys) on the same signal.
// Part 1: s_delay and tap line up to the exact sample, also in the output path.
// Part 2: one to three tones with ADC offsets, noise and OUT2 -> IN1 leakage.
// The result is the amplitude of each tone at IN2, relative to the canceller off.
`timescale 1ns/1ps
module tb_awc3_loop;
    localparam PATH = 15;          // OUT2 -> IN2, plus the OUT2 register = 16 samples
    localparam N = 16;
    localparam real PI = 3.14159265358979;

    reg clk = 0, rstn = 0;
    always #4 clk = ~clk;          // 125 MHz
    integer failed = 0;

    // --- Part 1: awc_fir_lms alone ---
    reg lms_rstn = 0, p_en = 1;
    reg signed [13:0] pr = 0, pe = 0;
    reg [5:0] p_delay = 19, p_tap = 4;
    reg [3:0] p_idx = 0;
    wire signed [13:0] p_anti;
    wire signed [17:0] p_w;
    awc_fir_lms #(.N(N)) lms (.clk(clk), .rstn(lms_rstn), .enable(p_en), .ref_in(pr), .err_in(pe),
                 .s_delay(p_delay), .tap(p_tap), .dc_en(1'b0), .mu_shift(4'd0), .w_idx(p_idx),
                 .anti_out(p_anti), .w_out(p_w));

    // One pulse on ref, one on err. Only the weight whose delay matches may move.
    // The lag is s_delay + 2 in awc_lms.v, plus one clock of the longer adder tree.
    task alignment(input [5:0] sd, input [5:0] tp, input integer lag, input integer want);
        integer m;
        begin
            p_delay = sd; p_tap = tp; lms_rstn = 0; pr = 0; pe = 0;
            repeat (600) @(negedge clk);
            lms_rstn = 1;
            @(negedge clk);
            for (m = 0; m < lag + 20; m = m + 1) begin
                pr = (m == 0) ? 4000 : 0;
                pe = (m == lag) ? 4000 : 0;
                @(negedge clk);
            end
            for (m = 0; m < N; m = m + 1) begin
                p_idx = m;
                repeat (2) @(negedge clk);
                if ((p_w != 0) !== (m == want)) begin
                    $display("FAIL: s_delay %0d, tap %0d, lag %0d: weight %0d = %0d", sd, tp, lag, m, p_w);
                    failed = failed + 1;
                end
            end
        end
    endtask

    task alignments(input [5:0] sd, input [5:0] tp);
        integer q;
        begin
            for (q = 0; q < N; q = q + 5) begin
                alignment(sd, tp, sd + 3 + q * tp, q);
                alignment(sd, tp, sd + 2 + q * tp, -1);
                alignment(sd, tp, sd + 4 + q * tp, -1);
            end
        end
    endtask

    // Output path: teach one weight with a pulse pair, then look for its echo.
    // The weight must act q * tap samples after weight 0 would.
    task output_tap(input [5:0] tp, input integer q);
        integer m, at, peak_v;
        begin
            alignment(19, tp, 22 + q * tp, q);
            pr = 0; pe = 0; at = -1; peak_v = 0;
            repeat (600) @(negedge clk);
            for (m = 0; m < 560; m = m + 1) begin
                pr = (m == 0) ? 8000 : 0;
                @(negedge clk);
                if (p_anti != 0) begin at = m; peak_v = p_anti; end
            end
            // ref register, xo, p, s4, sum, anti_out: index 5 for weight 0
            if (at != 5 + q * tp || peak_v >= 0) begin
                $display("FAIL: tap %0d, weight %0d acts at %0d (%0d), expected %0d", tp, q, at, peak_v, 5 + q * tp);
                failed = failed + 1;
            end
        end
    endtask

    // --- Part 2: two complete blocks, each in its own loop ---
    reg signed [13:0] a3 = 0, b3 = 0, a2 = 0, b2 = 0;
    wire signed [13:0] o3, o2;
    reg [31:0] addr = 0, wdata = 0;
    reg wen = 0;
    wire [31:0] rd3;
    awc3_sys #(.N(N)) dut (.clk_i(clk), .rstn_i(rstn), .dat_a_i(a3), .dat_b_i(b3), .dat_a_o(), .dat_b_o(o3),
                 .sys_addr(addr), .sys_wdata(wdata), .sys_wen(wen), .sys_ren(1'b0),
                 .sys_rdata(rd3), .sys_err(), .sys_ack());
    awc_sys old (.clk_i(clk), .rstn_i(rstn), .dat_a_i(a2), .dat_b_i(b2), .dat_a_o(), .dat_b_o(o2),
                 .sys_addr(addr), .sys_wdata(wdata), .sys_wen(wen && addr != 32'h1C && addr != 32'h08),
                 .sys_ren(1'b0), .sys_rdata(), .sys_err(), .sys_ack());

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

    integer l3 [0:PATH+1];
    integer l2 [0:PATH+1];
    integer k, q, seed = 1, peak, fd;
    real ph [0:2];
    real hz [0:2];
    real db3 [0:2];
    real db2 [0:2];
    real si3 [0:2];
    real co3 [0:2];
    real si2 [0:2];
    real co2 [0:2];
    integer nt;

    task restart;
        begin
            rstn = 0; a3 = 0; b3 = 0; a2 = 0; b2 = 0;
            for (k = 0; k <= PATH + 1; k = k + 1) begin l3[k] = 0; l2[k] = 0; end
            for (k = 0; k < 3; k = k + 1) ph[k] = k;      // different start phases
            repeat (700) @(negedge clk);
            rstn = 1;
        end
    endtask

    // All tones together are 0.3 V at most. Frequencies: multiples of 10 kHz.
    task run(input integer samples);
        integer m; real d, amp, e3, e2;
        begin
            amp = 0.3 * 8192 / nt; peak = 0;
            for (k = 0; k < 3; k = k + 1) begin si3[k] = 0; co3[k] = 0; si2[k] = 0; co2[k] = 0; end
            for (m = 0; m < samples; m = m + 1) begin
                @(negedge clk);
                for (k = PATH + 1; k > 0; k = k - 1) begin l3[k] = l3[k-1]; l2[k] = l2[k-1]; end
                l3[0] = o3; l2[0] = o2;
                if (o3 > peak) peak = o3;
                if (-o3 > peak) peak = -o3;
                d = 0;
                for (k = 0; k < nt; k = k + 1) begin
                    ph[k] = ph[k] + 2 * PI * hz[k] / 125.0e6;
                    d = d + amp * $sin(ph[k]);
                end
                // leakage fitted to the board at 1-5 MHz, growing with frequency
                a3 = adc(d + 31 + 0.0426 * l3[PATH] - 0.0418 * l3[PATH+1] + $dist_normal(seed, 0, 5));
                a2 = adc(d + 31 + 0.0426 * l2[PATH] - 0.0418 * l2[PATH+1] + $dist_normal(seed, 0, 5));
                b3 = adc(0.508 * d + 0.55 * l3[PATH] - 190 + $dist_normal(seed, 0, 5));
                b2 = adc(0.508 * d + 0.55 * l2[PATH] - 190 + $dist_normal(seed, 0, 5));
                if (fd != 0 && m % 5 == 0) $fwrite(fd, "%0d,%0d,%0d\n", m, b2, b3);
                if (m >= samples - 12500)           // 100 us, whole periods
                    for (k = 0; k < nt; k = k + 1) begin
                        si3[k] = si3[k] + b3 * $sin(ph[k]); co3[k] = co3[k] + b3 * $cos(ph[k]);
                        si2[k] = si2[k] + b2 * $sin(ph[k]); co2[k] = co2[k] + b2 * $cos(ph[k]);
                    end
            end
            for (k = 0; k < nt; k = k + 1) begin
                db3[k] = 20 * $log10(2 * $sqrt(si3[k]*si3[k] + co3[k]*co3[k]) / 12500 / (0.508 * amp) + 1e-9);
                db2[k] = 20 * $log10(2 * $sqrt(si2[k]*si2[k] + co2[k]*co2[k]) / 12500 / (0.508 * amp) + 1e-9);
            end
        end
    endtask

    // Cancel from a fresh start; every tone must end below `want` dB.
    task cancel(input integer n, input real f0, input real f1, input real f2,
                input integer samples, input real want);
        begin
            nt = n; hz[0] = f0 * 1e6; hz[1] = f1 * 1e6; hz[2] = f2 * 1e6;
            restart;
            write(32'h00, 2);
            run(samples);
            for (k = 0; k < nt; k = k + 1) begin
                $display("  %5.2f MHz (%0d at once): 2 weights %6.1f dB, %0d weights %6.1f dB",
                         hz[k] / 1e6, nt, db2[k], N, db3[k]);
                if (!(db3[k] < want)) begin
                    $display("FAIL: expected below %0.0f dB", want); failed = failed + 1;
                end
            end
            $write("    weights:");
            for (q = 0; q < N; q = q + 1) begin
                write(32'h28, q); addr = 32'h0C; repeat (3) @(negedge clk);
                $write(" %0.3f", $itor($signed(rd3)) / 16384.0);
            end
            $display("");
        end
    endtask

    reg [8*200-1:0] csv;
    initial begin
        fd = 0;
        alignments(19, 4); alignments(0, 2); alignments(63, 32);
        output_tap(4, 0); output_tap(4, 15); output_tap(2, 7); output_tap(32, 15);

        // After reset: silent, right ID, tap limited to 2-32.
        nt = 1; hz[0] = 3.0e6;
        restart; run(13000);
        if (peak != 0 || db3[0] < -0.5 || db3[0] > 0.5) begin
            $display("FAIL: not silent after reset, peak %0d", peak); failed = failed + 1; end
        addr = 32'h14; repeat (3) @(negedge clk);
        if (rd3 !== 32'h41574333) begin $display("FAIL: ID %h", rd3); failed = failed + 1; end
        write(32'h1C, 0);  addr = 32'h1C; repeat (3) @(negedge clk);
        if (rd3 !== 2)  begin $display("FAIL: tap 0 stored as %0d", rd3); failed = failed + 1; end
        write(32'h1C, 63); addr = 32'h1C; repeat (3) @(negedge clk);
        if (rd3 !== 32) begin $display("FAIL: tap 63 stored as %0d", rd3); failed = failed + 1; end

        cancel(1, 3.0, 0, 0, 100000, -60);
        cancel(1, 1.0, 0, 0, 100000, -60);
        cancel(1, 5.0, 0, 0, 100000, -60);
        if ($value$plusargs("csv=%s", csv)) fd = $fopen(csv, "w");
        cancel(2, 2.0, 5.0, 0, 125000, -50);
        if (fd != 0) begin $fclose(fd); fd = 0; end
        // The two-weight block must fail here, or the test proves nothing.
        if (db2[0] < -20 && db2[1] < -20) begin
            $display("FAIL: two weights were not expected to cancel two tones"); failed = failed + 1; end
        cancel(2, 1.3, 3.7, 0, 125000, -50);
        cancel(3, 1.3, 2.9, 4.6, 250000, -50);
        cancel(2, 3.0, 3.5, 0, 250000, -40);

        // Output limit: with the path broken (IN2 sees only the tone) the
        // weights run away; OUT2 must stop at 0.5 V and the weights must not wrap.
        restart;
        write(32'h08, 0); write(32'h00, 2);
        a3 = 0; peak = 0;
        for (q = 0; q < 60000; q = q + 1) begin
            @(negedge clk);
            a3 = adc(8000 * $sin(2 * PI * q / 50.0)); b3 = a3;
            if (o3 > peak) peak = o3;
            if (-o3 > peak) peak = -o3;
            if (dut.i_lms.g_w[0].w[47:42] != 0 && dut.i_lms.g_w[0].w[47:42] != 6'h3f) begin
                $display("FAIL: weight 0 left the 4-bit range"); failed = failed + 1; q = 60000; end
        end
        $display("  broken loop: OUT2 peak %0d codes", peak);
        if (peak != 4096) begin $display("FAIL: expected a peak of 4096"); failed = failed + 1; end

        if (failed == 0) $display("RESULT: PASS"); else $display("RESULT: FAIL (%0d)", failed);
        $finish;
    end
endmodule
