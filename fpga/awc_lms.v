// Real-time cancellation of one changing tone (1-5 MHz) at 125 MS/s.
//
//   ref_in   IN1, tap of the disturbance
//   err_in   IN2, what is left at node N
//   anti_out OUT2, the anti-wave
//
// anti = w0 * ref[n] + w1 * ref[n-TAP]. Two weights can set any amplitude and
// phase of a single tone. They are adapted with delayed filtered-x LMS:
//   w -= mu * err * ref, with ref delayed by the OUT2 -> IN2 loop latency.
module awc_lms #(
    parameter TAP   = 10,    // about a quarter period at 3 MHz
    parameter LIMIT = 4096   // output limit in DAC codes, 4096 = 0.5 V
) (
    input  wire               clk,
    input  wire               rstn,
    input  wire               enable,    // 0: output silent, weights cleared
    input  wire signed [13:0] ref_in,
    input  wire signed [13:0] err_in,
    input  wire        [5:0]  s_delay,   // loop latency in samples
    input  wire        [3:0]  mu_shift,  // larger = slower adaptation
    output reg  signed [13:0] anti_out
);
    // Weights: 4 integer bits (with sign) and 28 fractional bits.
    localparam W = 32;
    localparam signed [W:0] W_MAX = (33'sd1 <<< (W - 1)) - 1;

    // History of the reference signal.
    reg signed [13:0] hist [0:127];
    integer i;
    always @(posedge clk) begin
        hist[0] <= ref_in;
        for (i = 1; i < 128; i = i + 1)
            hist[i] <= hist[i-1];
    end

    // Anti-wave: two multiplications, sum, rounding, limit.
    reg signed [W-1:0] w0, w1;
    wire signed [17:0] c0 = w0[W-1 -: 18];   // 14 fractional bits
    wire signed [17:0] c1 = w1[W-1 -: 18];
    reg signed [31:0] p0, p1;
    wire signed [32:0] sum = p0 + p1 + 33'sd8192;
    wire signed [18:0] y = sum >>> 14;

    always @(posedge clk) begin
        p0 <= hist[0] * c0;
        p1 <= hist[TAP] * c1;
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

    wire [6:0] d0 = s_delay;
    wire [6:0] d1 = s_delay + TAP;
    reg signed [27:0] g0, g1;

    always @(posedge clk) begin
        g0 <= err_in * hist[d0];
        g1 <= err_in * hist[d1];
        if (!rstn || !enable) begin
            w0 <= 0;
            w1 <= 0;
        end else begin
            w0 <= sat(w0 - (g0 >>> mu_shift));
            w1 <= sat(w1 - (g1 >>> mu_shift));
        end
    end
endmodule
