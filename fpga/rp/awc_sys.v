// AWC block for the Red Pitaya v0.94 project, in place of red_pitaya_pid.
// Same ports as red_pitaya_pid, so the top file needs one changed line.
//
//   IN1 (dat_a_i)  reference      OUT1 (dat_a_o)  silent, OUT1 comes from the generator
//   IN2 (dat_b_i)  residual       OUT2 (dat_b_o)  depends on the mode
//
// Registers (base 0x40300000):
//   0x00  mode       0 off, 1 IN1 straight to OUT2 (latency test), 2 cancel
//   0x04  s_delay    OUT2 -> IN2 latency in samples, plus 3 (default 34)
//   0x08  mu_shift   adaptation step, larger = slower (default 2)
//   0x0C  w0         current weight 0, 14 fractional bits (read only)
//   0x10  w1         current weight 1 (read only)
//   0x14  id         0x41574331, "AWC1" (read only)
//   0x18  filt_en    1: 5-sample moving average on IN1 before awc_lms (default 1)
module awc_sys (
    input                 clk_i,
    input                 rstn_i,
    input      [ 14-1: 0] dat_a_i,
    input      [ 14-1: 0] dat_b_i,
    output     [ 14-1: 0] dat_a_o,
    output     [ 14-1: 0] dat_b_o,
    input      [ 32-1: 0] sys_addr,
    input      [ 32-1: 0] sys_wdata,
    input                 sys_wen,
    input                 sys_ren,
    output reg [ 32-1: 0] sys_rdata,
    output reg            sys_err,
    output reg            sys_ack
);
    localparam [31:0] ID = 32'h41574331;

    reg [1:0] mode;
    reg [5:0] s_delay;
    reg [3:0] mu_shift;
    reg       filt_en;

    always @(posedge clk_i) begin
        if (!rstn_i) begin
            mode     <= 2'd0;      // start silent
            s_delay  <= 6'd34;
            mu_shift <= 4'd2;
            filt_en  <= 1'b1;      // filter on by default
        end else if (sys_wen) begin
            if (sys_addr[19:0] == 20'h00) mode     <= sys_wdata[1:0];
            if (sys_addr[19:0] == 20'h04) s_delay  <= sys_wdata[5:0];
            if (sys_addr[19:0] == 20'h08) mu_shift <= sys_wdata[3:0];
            if (sys_addr[19:0] == 20'h18) filt_en  <= sys_wdata[0];
        end
    end

    // 5-sample moving average on the reference (IN1). This removes the
    // ~24-25 MHz ringing that destabilises the loop near 4.5-5 MHz. The
    // filter response is zero at k * 25 MHz (= Fs / 5).
    //
    // It sits in front of awc_lms's own history buffer, so it does not
    // change the s_delay calibration. s_delay still measures only the
    // analog OUT2 -> IN2 loop (mode 1 test), which stays unfiltered.
    reg signed [13:0] ref_hist [0:4];
    integer k;
    always @(posedge clk_i) begin
        ref_hist[0] <= dat_a_i;
        for (k = 1; k < 5; k = k + 1)
            ref_hist[k] <= ref_hist[k-1];
    end

    reg signed [16:0] ref_sum;
    always @(posedge clk_i)
        ref_sum <= ref_hist[0] + ref_hist[1] + ref_hist[2] + ref_hist[3] + ref_hist[4];

    // Divide by 5: multiply by round(2^18 / 5) = 52429, then shift right
    // by 18 bits. Error below 0.01%. The "+ 2^17" term rounds to nearest.
    reg signed [34:0] ref_scaled;
    always @(posedge clk_i)
        ref_scaled <= ref_sum * 18'sd52429 + 35'sd131072;

    wire signed [13:0] ref_avg    = ref_scaled[31:18];
    wire signed [13:0] ref_for_lms = filt_en ? ref_avg : dat_a_i;

    wire signed [13:0] anti;
    wire signed [17:0] w0, w1;

    awc_lms i_lms (
        .clk(clk_i), .rstn(rstn_i), .enable(mode == 2'd2),
        .ref_in(ref_for_lms), .err_in(dat_b_i),
        .s_delay(s_delay), .mu_shift(mu_shift),
        .anti_out(anti), .w0_out(w0), .w1_out(w1)
    );

    reg [13:0] out_b;
    always @(posedge clk_i) begin
        if (!rstn_i)            out_b <= 14'd0;
        else if (mode == 2'd1)  out_b <= dat_a_i;
        else if (mode == 2'd2)  out_b <= anti;
        else                    out_b <= 14'd0;
    end

    assign dat_a_o = 14'd0;
    assign dat_b_o = out_b;

    wire sys_en = sys_wen | sys_ren;

    always @(posedge clk_i) begin
        if (!rstn_i) begin
            sys_err <= 1'b0;
            sys_ack <= 1'b0;
        end else begin
            sys_err <= 1'b0;
            sys_ack <= sys_en;
            case (sys_addr[19:0])
                20'h00:  sys_rdata <= {30'd0, mode};
                20'h04:  sys_rdata <= {26'd0, s_delay};
                20'h08:  sys_rdata <= {28'd0, mu_shift};
                20'h0C:  sys_rdata <= {{14{w0[17]}}, w0};
                20'h10:  sys_rdata <= {{14{w1[17]}}, w1};
                20'h14:  sys_rdata <= ID;
                20'h18:  sys_rdata <= {31'd0, filt_en};
                default: sys_rdata <= 32'd0;
            endcase
        end
    end
endmodule
