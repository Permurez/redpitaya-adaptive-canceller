// AWC3: awc_sys.v with the 16-weight canceller, for several tones at once.
// AWC block for the Red Pitaya v0.94 project, in place of red_pitaya_pid.
// Same ports as red_pitaya_pid, so the top file needs one changed line.
//
//   IN1 (dat_a_i)  reference      OUT1 (dat_a_o)  silent, OUT1 comes from the generator
//   IN2 (dat_b_i)  residual       OUT2 (dat_b_o)  depends on the mode
//
// Registers (base 0x40300000):
//   0x00  mode       0 off, 1 IN1 straight to OUT2 (latency test), 2 cancel
//                    OUT2 is limited to +-0.5 V in modes 1 and 2
//   0x04  s_delay    OUT2 -> IN2 latency in samples, plus 3 (default 19)
//   0x08  mu_shift   adaptation step, larger = slower, 0-11 (default 4)
//   0x0C  w          the weight picked by w_idx, 14 fractional bits (read only)
//   0x10  n_weights  number of weights (read only)
//   0x14  id         0x41574333, "AWC3" (read only)
//   0x18  filt_en    1: 5-sample moving average on IN1 before the canceller (default 1)
//   0x1C  tap        samples between neighbouring weights, 2-32 (default 4)
//                    values outside 2-32 are stored as the nearest limit
//   0x20  dc_en      1: remove the DC offset of IN1 and IN2 inside the canceller (default 1),
//                    tracked all the time; 0 is for A/B tests
//   0x24  filt_m1    1: the same 5-sample average on IN1 in mode 1 too (default 1).
//                    It adds 5 samples to the delay measured in mode 1, so
//                    s_delay = measured - 5 + 3. With 0, OUT2 -> IN1 leakage
//                    near 24 MHz can make mode 1 oscillate.
//   0x28  w_idx      which weight register 0x0C shows (default 0)
module awc3_sys #(
    parameter N = 16         // number of weights
) (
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
    localparam [31:0] ID = 32'h41574333;
    localparam signed [13:0] LIMIT = 14'sd4096;   // 0.5 V in DAC codes

    reg [1:0] mode;
    reg [5:0] s_delay;
    reg [3:0] mu_shift;
    reg       filt_en;
    reg [5:0] tap;
    reg       dc_en;
    reg       filt_m1;
    reg [3:0] w_idx;

    always @(posedge clk_i) begin
        if (!rstn_i) begin
            mode     <= 2'd0;      // start silent
            s_delay  <= 6'd19;
            mu_shift <= 4'd4;
            filt_en  <= 1'b1;      // filter on by default
            tap      <= 6'd4;
            w_idx    <= 4'd0;
            filt_m1  <= 1'b1;
            dc_en    <= 1'b1;      // the offsets set the floor, measured on the board
        end else if (sys_wen) begin
            if (sys_addr[19:0] == 20'h00) mode     <= sys_wdata[1:0];
            if (sys_addr[19:0] == 20'h04) s_delay  <= sys_wdata[5:0];
            if (sys_addr[19:0] == 20'h08) mu_shift <= sys_wdata[3:0];
            if (sys_addr[19:0] == 20'h18) filt_en  <= sys_wdata[0];
            if (sys_addr[19:0] == 20'h1C) tap      <= (sys_wdata[5:0] < 2) ? 6'd2 : (sys_wdata[5:0] > 32) ? 6'd32 : sys_wdata[5:0];
            if (sys_addr[19:0] == 20'h20) dc_en    <= sys_wdata[0];
            if (sys_addr[19:0] == 20'h24) filt_m1  <= sys_wdata[0];
            if (sys_addr[19:0] == 20'h28) w_idx    <= sys_wdata[3:0];
        end
    end

    // 5-sample moving average on the reference (IN1). This removes the
    // ~24-25 MHz ringing that destabilises the loop near 4.5-5 MHz. The
    // filter response is zero at k * 25 MHz (= Fs / 5).
    //
    // It sits in front of the canceller's own history buffer, so it does not
    // change the s_delay calibration. s_delay still measures only the
    // analog OUT2 -> IN2 loop. Mode 1 does include the filter when filt_m1 = 1.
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
    wire signed [17:0] w;

    awc_fir_lms #(.N(N), .LIMIT(LIMIT)) i_lms (
        .clk(clk_i), .rstn(rstn_i), .enable(mode == 2'd2),
        .ref_in(ref_for_lms), .err_in(dat_b_i),
        .s_delay(s_delay), .tap(tap), .dc_en(dc_en), .mu_shift(mu_shift),
        .w_idx(w_idx), .anti_out(anti), .w_out(w)
    );

    // Mode 1 passes IN1, filtered or raw, with the output limit of the canceller.
    wire signed [13:0] in1 = filt_m1 ? ref_avg : dat_a_i;
    wire signed [13:0] in1_lim = (in1 > LIMIT) ? LIMIT : (in1 < -LIMIT) ? -LIMIT : in1;

    reg [13:0] out_b;
    always @(posedge clk_i) begin
        if (!rstn_i)            out_b <= 14'd0;
        else if (mode == 2'd1)  out_b <= in1_lim;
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
                20'h0C:  sys_rdata <= {{14{w[17]}}, w};
                20'h10:  sys_rdata <= N;
                20'h14:  sys_rdata <= ID;
                20'h18:  sys_rdata <= {31'd0, filt_en};
                20'h1C:  sys_rdata <= {26'd0, tap};
                20'h20:  sys_rdata <= {31'd0, dc_en};
                20'h24:  sys_rdata <= {31'd0, filt_m1};
                20'h28:  sys_rdata <= {28'd0, w_idx};
                default: sys_rdata <= 32'd0;
            endcase
        end
    end
endmodule
