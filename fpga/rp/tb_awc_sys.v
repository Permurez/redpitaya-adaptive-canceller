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
    integer failed = 0, n;
    reg [31:0] v;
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

        if (failed == 0) $display("RESULT: PASS"); else $display("RESULT: FAIL (%0d)", failed);
        $finish;
    end
endmodule
