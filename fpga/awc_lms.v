// Real-time cancellation of one changing tone (1-5 MHz) at 125 MS/s.
//
//   ref_in   IN1, tap of the disturbance
//   err_in   IN2, what is left at node N
//   anti_out OUT2, the anti-wave
//
// anti = w0 * ref[n] + w1 * ref[n-tap]. Two weights can set any amplitude and
// phase of a single tone, unless tap is a multiple of half its period (tap 10:
// k * 6.25 MHz). They are adapted with delayed LMS:
//   w -= mu * err * ref, with ref delayed by the OUT2 -> IN2 loop latency.
//
// A DC offset on ref and err adds a constant to err * ref and pulls the weights
// away from the best point. dc_en = 1 removes the mean of both inputs first.

// DC blocker, first-order high-pass, one clock of latency in both settings.
// Corner = Fs / (2 pi 2^K): K = 12 gives 4.9 kHz, time constant 33 us.
// acc integrates the output itself, so the mean of the output settles to zero
// with no rounding bias. acc also runs while en = 0: no settling after switch-on.
module dc_block #(
    parameter K = 12
) (
    input  wire               clk,
    input  wire               rstn,
    input  wire               en,        // 0: pass x through
    input  wire signed [13:0] x,
    output reg  signed [13:0] y
);
    reg  signed [14+K:0] acc;
    wire signed [14:0]   dc   = acc >>> K;
    wire signed [15:0]   diff = x - dc;

    always @(posedge clk) begin
        if (!rstn) acc <= 0;
        else       acc <= acc + diff;

        if (!en)                  y <= x;
        else if (diff > 16'sd8191)  y <= 14'sd8191;
        else if (diff < -16'sd8192) y <= -14'sd8192;
        else                      y <= diff[13:0];
    end
endmodule

module awc_lms #(
    parameter LIMIT = 4096   // output limit in DAC codes, 4096 = 0.5 V
) (
    input  wire               clk,
    input  wire               rstn,
    input  wire               enable,    // 0: output silent, weights cleared
    input  wire signed [13:0] ref_in,
    input  wire signed [13:0] err_in,
    input  wire        [5:0]  s_delay,   // loop latency in samples, plus 3 for this module
    input  wire        [5:0]  tap,       // samples between the two weights, 1-63
    input  wire               dc_en,     // 1: remove DC from ref_in and err_in
    input  wire        [3:0]  mu_shift,  // larger = slower adaptation
    output reg  signed [13:0] anti_out,
    output wire signed [17:0] w0_out,    // current weights, for monitoring
    output wire signed [17:0] w1_out
);
    // Weights: 4 integer bits (with sign) and 28 fractional bits.
    localparam W = 32;
    localparam signed [W:0] W_MAX = (33'sd1 <<< (W - 1)) - 1;

    wire signed [13:0] ref_ac, err_ac;
    dc_block i_dc_ref (.clk(clk), .rstn(rstn), .en(dc_en), .x(ref_in), .y(ref_ac));
    dc_block i_dc_err (.clk(clk), .rstn(rstn), .en(dc_en), .x(err_in), .y(err_ac));

    // History of the reference signal.
    reg signed [13:0] hist [0:127];
    integer i;
    always @(posedge clk) begin
        hist[0] <= ref_ac;
        for (i = 1; i < 128; i = i + 1)
            hist[i] <= hist[i-1];
    end

    // Registered history reads, so the wide multiplexers get a clock of their own.
    // That clock is made up for: ref_tap takes hist[tap-1], and x0, x1 line up
    // with err_ac, which is one clock late as well. s_delay keeps its meaning.
    wire [6:0] tap_rd = tap - 6'd1;
    reg  [6:0] d1;
    reg signed [13:0] ref_tap, x0, x1;
    always @(posedge clk) begin
        d1      <= s_delay + tap;
        ref_tap <= hist[tap_rd];
        x0      <= hist[s_delay];
        x1      <= hist[d1];
    end

    // Anti-wave in three clock steps: multiply, add with rounding, limit.
    reg signed [W-1:0] w0, w1;
    reg signed [17:0] c0, c1;               // weights rounded to 14 fractional bits
    assign w0_out = c0;
    assign w1_out = c1;
    reg signed [31:0] p0, p1;
    reg signed [32:0] sum;
    wire signed [18:0] y = sum >>> 14;

    always @(posedge clk) begin
        c0 <= w0[W-1 -: 18];
        c1 <= w1[W-1 -: 18];
        p0 <= hist[0] * c0;
        p1 <= ref_tap * c1;
        sum <= p0 + p1 + 33'sd8192;
        if (!rstn || !enable)  anti_out <= 0;
        else if (y >  LIMIT)   anti_out <= LIMIT;
        else if (y < -LIMIT)   anti_out <= -LIMIT;
        else                   anti_out <= y[13:0];
    end

    // Weight update with saturation.
    function signed [W-1:0] sat(input signed [W:0] v);
        if (v > W_MAX)       sat = W_MAX[W-1:0];
        else if (v < -W_MAX) sat = -W_MAX[W-1:0];
        else                 sat = v[W-1:0];
    endfunction

    reg signed [27:0] g0, g1, s0, s1;

    // Three steps: gradient, scaled gradient, new weight.
    always @(posedge clk) begin
        g0 <= err_ac * x0;
        g1 <= err_ac * x1;
        s0 <= g0 >>> mu_shift;
        s1 <= g1 >>> mu_shift;
        if (!rstn || !enable) begin
            w0 <= 0;
            w1 <= 0;
        end else begin
            w0 <= sat(w0 - s0);
            w1 <= sat(w1 - s1);
        end
    end
endmodule
