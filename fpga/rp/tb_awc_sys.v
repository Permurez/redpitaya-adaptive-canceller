// Bus test for awc_sys: reset state, register access, the three modes.
`timescale 1ns/1ps
module tb_awc_sys;
    reg clk = 0, rstn = 0;
    reg [13:0] a = 0, b = 0;
    wire [13:0] out_a, out_b;
    reg [31:0] addr = 0, wdata = 0;
    reg wen = 0, ren = 0;
    wire [31:0] rdata;
    wire err, ack;
    integer failed = 0, n, p;
    reg [31:0] v;
    reg signed [13:0] seq25 [0:4];   // 25 MHz, period 5 samples, zero mean
    reg signed [13:0] seq50 [0:4];   // 50 MHz, period 5 samples, zero mean
    initial begin
        seq25[0] = 1000; seq25[1] =  309; seq25[2] = -809; seq25[3] = -809; seq25[4] =  309;
        seq50[0] = 1000; seq50[1] = -809; seq50[2] =  309; seq50[3] =  309; seq50[4] = -809;
    end
    always #4 clk = ~clk;

    awc_sys dut (.clk_i(clk), .rstn_i(rstn), .dat_a_i(a), .dat_b_i(b), .dat_a_o(out_a), .dat_b_o(out_b),
                 .sys_addr(addr), .sys_wdata(wdata), .sys_wen(wen), .sys_ren(ren),
                 .sys_rdata(rdata), .sys_err(err), .sys_ack(ack));

    task write(input [31:0] ad, input [31:0] d);
        begin
            @(negedge clk); addr = ad; wdata = d; wen = 1;
            @(negedge clk); wen = 0;
        end
    endtask

    task read(input [31:0] ad, output [31:0] d);
        begin
            @(negedge clk); addr = ad; ren = 1;
            @(negedge clk); ren = 0;
            if (!ack) begin $display("FAIL: no ack at %h", ad); failed = failed + 1; end
            d = rdata;
        end
    endtask

    task check(input [255:0] what, input [31:0] got, input [31:0] want);
        if (got !== want) begin
            $display("FAIL: %0s = %h, expected %h", what, got, want); failed = failed + 1;
        end
    endtask

    initial begin
        repeat (5) @(negedge clk); rstn = 1;
        read(32'h14, v);  check("id", v, 32'h41574331);
        read(32'h00, v);  check("mode after reset", v, 0);
        read(32'h04, v);  check("s_delay after reset", v, 34);
        read(32'h08, v);  check("mu_shift after reset", v, 2);

        a = 14'h1234; repeat (5) @(negedge clk);
        check("OUT2 in mode 0", out_b, 0);
        check("OUT1", out_a, 0);

        write(32'h00, 1);
        for (n = 0; n < 20; n = n + 1) begin
            a = n * 300 - 3000;
            @(negedge clk);
            if (n > 2) check("OUT2 = IN1 after one register", out_b, (n * 300 - 3000) & 14'h3fff);
        end

        write(32'h04, 40); read(32'h04, v); check("s_delay write", v, 40);
        write(32'h08, 5);  read(32'h08, v); check("mu_shift write", v, 5);
        write(32'h00, 2);  read(32'h00, v); check("mode write", v, 2);
        write(32'h00, 0);  repeat (3) @(negedge clk);
        check("OUT2 after switching off", out_b, 0);
        read(32'h0C, v);   check("w0 after switching off", v, 0);

        // --- F6: reference filter, 5-sample average, zero at 25/50 MHz ---
        read(32'h18, v); check("filt_en after reset", v, 1);

        // DC: the filtered value should settle close to the input level.
        a = 1234; repeat (10) @(negedge clk);
        if (dut.ref_avg < 1230 || dut.ref_avg > 1238) begin
            $display("FAIL: ref_avg at DC = %0d, expected ~1234", dut.ref_avg); failed = failed + 1;
        end

        // 25 MHz, period 5 samples, zero mean: filter should give ~0.
        for (p = 0; p < 15; p = p + 1) begin
            a = seq25[p % 5]; @(negedge clk);
        end
        if (dut.ref_avg > 2 || dut.ref_avg < -2) begin
            $display("FAIL: ref_avg at 25 MHz = %0d, expected ~0", dut.ref_avg); failed = failed + 1;
        end

        // 50 MHz, period 5 samples, zero mean: filter should give ~0 too.
        for (p = 0; p < 15; p = p + 1) begin
            a = seq50[p % 5]; @(negedge clk);
        end
        if (dut.ref_avg > 2 || dut.ref_avg < -2) begin
            $display("FAIL: ref_avg at 50 MHz = %0d, expected ~0", dut.ref_avg); failed = failed + 1;
        end

        // Filter off: the LMS core must see the raw reference, unfiltered.
        write(32'h18, 0); read(32'h18, v); check("filt_en write 0", v, 0);
        a = 777; @(negedge clk);
        if (dut.ref_for_lms !== (777 & 14'h3fff)) begin
            $display("FAIL: ref_for_lms with filter off = %0d, expected 777", dut.ref_for_lms); failed = failed + 1;
        end
        write(32'h18, 1); read(32'h18, v); check("filt_en write 1", v, 1);

        if (failed == 0) $display("RESULT: PASS"); else $display("RESULT: FAIL (%0d)", failed);
        $finish;
    end
endmodule
