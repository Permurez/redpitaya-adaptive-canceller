// Real-time cancellation of several tones at once, at 125 MS/s.
// Same job and same ports as awc_lms.v, with N weights instead of two:
//
//   anti = sum over k of w[k] * ref[n - k*tap]
//
// Every tone needs two weights, so N = 16 leaves room for a few tones. The span
// (N-1)*tap sets how close two tones may be. tap = 4 repeats its phase at
// k * 15.6 MHz, which limits it to tones below about 12 MHz.
//
// Weights are adapted with delayed LMS in the DSP48 accumulators.
// Needs dc_block from awc_lms.v. The output adder tree is one clock longer than
// in awc_lms.v; the module makes up for it, so s_delay keeps its meaning.
module awc_fir_lms #(
    parameter N     = 16,    // number of weights, a multiple of 4, at most 16
    parameter LIMIT = 4096   // output limit in DAC codes, 4096 = 0.5 V
) (
    input  wire               clk,
    input  wire               rstn,
    input  wire               enable,    // 0: output silent, weights cleared
    input  wire signed [13:0] ref_in,
    input  wire signed [13:0] err_in,
    input  wire        [5:0]  s_delay,   // loop latency in samples, plus 3 for this module
    input  wire        [5:0]  tap,       // samples between neighbouring weights, 2-32
    input  wire               dc_en,     // 1: remove DC from ref_in and err_in
    input  wire        [3:0]  mu_shift,  // larger = slower adaptation, 0-11
    input  wire        [3:0]  w_idx,     // which weight to show on w_out
    output reg  signed [13:0] anti_out,
    output reg  signed [17:0] w_out      // 14 fractional bits
);
    // keep_hierarchy: otherwise Vivado moves the output register of the DC
    // blocker into a distant DSP48 and the 8 ns clock is missed by 0.35 ns.
    wire signed [13:0] ref_ac, err_ac;
    (* keep_hierarchy = "yes" *)
    dc_block i_dc_ref (.clk(clk), .rstn(rstn), .en(dc_en), .x(ref_in), .y(ref_ac));
    (* keep_hierarchy = "yes" *)
    dc_block i_dc_err (.clk(clk), .rstn(rstn), .en(dc_en), .x(err_in), .y(err_ac));

    integer i;

    // Reference for the update: delayed by the loop latency. The "+ 2" is one
    // clock for the longer adder tree and one for the err_s register.
    reg signed [13:0] hist [0:65];
    reg [6:0] d0;
    reg [4:0] tap_rd;
    always @(posedge clk) begin
        hist[0] <= ref_ac;
        for (i = 1; i < 66; i = i + 1)
            hist[i] <= hist[i-1];
        d0     <= s_delay + 7'd2;
        tap_rd <= tap - 6'd2;
    end

    // Two tapped delay lines, one for the output and one for the update.
    // Each step is a shift register plus an output register: tap clocks.
    wire signed [13:0] xo [0:N-1];
    wire signed [13:0] xu [0:N-1];
    reg  signed [13:0] xo0, xu0;
    always @(posedge clk) begin
        xo0 <= ref_ac;
        xu0 <= hist[d0];
    end
    assign xo[0] = xo0;
    assign xu[0] = xu0;

    // Error, scaled once for all weights.
    wire [3:0] sh = (mu_shift > 4'd11) ? 4'd0 : 4'd11 - mu_shift;
    reg signed [24:0] err_s;
    always @(posedge clk) err_s <= $signed({{11{err_ac[13]}}, err_ac}) <<< sh;

    wire signed [31:0] prod [0:N-1];
    wire signed [17:0] c_all [0:N-1];

    genvar k;
    generate
        for (k = 1; k < N; k = k + 1) begin : g_line
            reg signed [13:0] so [0:31];
            reg signed [13:0] su [0:31];
            reg signed [13:0] qo, qu;
            integer j;
            always @(posedge clk) begin
                so[0] <= xo[k-1];
                su[0] <= xu[k-1];
                for (j = 1; j < 32; j = j + 1) begin
                    so[j] <= so[j-1];
                    su[j] <= su[j-1];
                end
                qo <= so[tap_rd];
                qu <= su[tap_rd];
            end
            assign xo[k] = qo;
            assign xu[k] = qu;
        end

        // One weight: 9 integer bits (with sign) and 39 fractional bits. It is
        // held at about +-7, so the 18-bit copy (4 integer bits) never wraps.
        for (k = 0; k < N; k = k + 1) begin : g_w
            reg signed [38:0] m;
            reg signed [47:0] w;
            reg signed [17:0] c;
            reg signed [31:0] p;
            reg hi, lo;
            always @(posedge clk) begin
                m  <= err_s * xu[k];
                hi <= $signed(w[47:39]) >= 7;
                lo <= $signed(w[47:39]) < -7;
                if (!rstn || !enable)                     w <= 0;
                else if (!((hi && m[38]) || (lo && !m[38]))) w <= w - m;
                c <= w[42:25];
                p <= xo[k] * c;
            end
            assign prod[k]  = p;
            assign c_all[k] = c;
        end
    endgenerate

    // Adder tree: four products, then all groups with rounding, then the limit.
    reg signed [33:0] s4 [0:N/4-1];
    reg signed [35:0] total, sum;
    always @(posedge clk)
        for (i = 0; i < N / 4; i = i + 1)
            s4[i] <= prod[4*i] + prod[4*i+1] + prod[4*i+2] + prod[4*i+3];

    always @* begin
        total = 36'sd8192;
        for (i = 0; i < N / 4; i = i + 1)
            total = total + s4[i];
    end

    wire signed [21:0] y = sum >>> 14;
    always @(posedge clk) begin
        sum <= total;
        if (!rstn || !enable)  anti_out <= 0;
        else if (y >  LIMIT)   anti_out <= LIMIT;
        else if (y < -LIMIT)   anti_out <= -LIMIT;
        else                   anti_out <= y[13:0];
        w_out <= (w_idx < N) ? c_all[w_idx] : 18'sd0;
    end
endmodule
