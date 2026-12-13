// Behavioural models of 7-series hard blocks, written for the image reader in xray.py.
// They follow the published primitive descriptions (UG473 for block RAM) and are not
// derived from vendor simulation sources. Timing, collisions between ports and
// error checking are not modelled.

/* verilator lint_off MULTIDRIVEN */
/* verilator lint_off WIDTH */
/* verilator lint_off UNUSED */

// One 18 Kbit half of a block RAM tile. A RAMB36 is two halves that share their address
// and control pins, so it needs no model of its own.
// Widths are 0 (port unused), 1, 2, 4, 9 or 18; the 36-bit simple dual port mode reads
// on port A (DOB carries the upper half) and writes on port B (DIB carries the upper half).
module xc7_ramb18 #(
    parameter integer READ_WIDTH_A = 0, WRITE_WIDTH_A = 0, READ_WIDTH_B = 0, WRITE_WIDTH_B = 0,
    parameter SDP_READ = 0, SDP_WRITE = 0,
    parameter integer WRITE_MODE_A = 0, WRITE_MODE_B = 0,       // 0 write first, 1 read first, 2 no change
    parameter DOA_REG = 0, DOB_REG = 0,
    parameter [17:0] INIT_A = 0, INIT_B = 0, SRVAL_A = 0, SRVAL_B = 0,
    parameter [16383:0] INIT = 0,
    parameter [2047:0] INITP = 0
) (
    input clka, clkb, ena, enb, regcea, regceb, rstrama, rstramb, rstrega, rstregb,
    input [13:0] addra, addrb,
    input [15:0] dia, dib,
    input [1:0] dipa, dipb,
    input [1:0] wea,
    input [3:0] webwe,
    output [15:0] doa, dob,
    output [1:0] dopa, dopb
);
    reg [16383:0] mem = INIT;
    reg [2047:0] memp = INITP;
    reg [17:0] latch_a = INIT_A, latch_b = INIT_B, reg_a = INIT_A, reg_b = INIT_B;

    function automatic integer data_bits(input integer width);
        data_bits = width == 36 ? 32 : width == 18 ? 16 : width == 9 ? 8 : width;
    endfunction

    // The word of the given width that holds bit address a: {parity, data}, low bits first.
    function automatic [35:0] word(input integer width, input [13:0] a);
        integer d, p, i, base;
        begin
            d = data_bits(width);
            p = d / 8;
            base = (a / d) * d;
            word = 36'd0;
            for (i = 0; i < d; i = i + 1) word[i] = mem[base + i];
            for (i = 0; i < p; i = i + 1) word[32 + i] = memp[(a / d) * p + i];
        end
    endfunction

    // Writes are scheduled, so a read on either port in the same clock edge sees the old
    // word, as the device does when both ports share a clock.
    task automatic store(input integer width, input [13:0] a, input [3:0] bytes, input [31:0] data, input [3:0] parity);
        integer d, p, i, base;
        begin
            d = data_bits(width);
            p = d / 8;
            base = (a / d) * d;
            for (i = 0; i < d; i = i + 1)
                if (bytes[d < 8 ? 0 : i / 8]) mem[base + i] <= data[i];
            for (i = 0; i < p; i = i + 1)
                if (bytes[i]) memp[(a / d) * p + i] <= parity[i];
        end
    endtask

    // The word a port reads in write-first mode: the stored word with the bits it is
    // writing on this edge laid over it.
    function automatic [35:0] overlaid(input integer width, input [13:0] a, input [35:0] old, input integer write_width,
                             input [3:0] bytes, input [31:0] data, input [3:0] parity);
        integer d, p, wd, wp, i, bit_at, wbase;
        begin
            d = data_bits(width);
            p = d / 8;
            wd = data_bits(write_width);
            wp = wd / 8;
            wbase = (a / wd) * wd;
            overlaid = old;
            for (i = 0; i < d; i = i + 1) begin
                bit_at = (a / d) * d + i;
                if (bit_at >= wbase && bit_at < wbase + wd && bytes[wd < 8 ? 0 : (bit_at - wbase) / 8])
                    overlaid[i] = data[bit_at - wbase];
            end
            for (i = 0; i < p; i = i + 1) begin
                bit_at = (a / d) * p + i;
                if (wp != 0 && bit_at >= (a / wd) * wp && bit_at < (a / wd) * wp + wp && bytes[bit_at - (a / wd) * wp])
                    overlaid[32 + i] = parity[bit_at - (a / wd) * wp];
            end
        end
    endfunction

    localparam integer RA = SDP_READ ? 36 : READ_WIDTH_A;
    localparam integer WB = SDP_WRITE ? 36 : WRITE_WIDTH_B;
    wire write_a = ena && !SDP_READ && WRITE_WIDTH_A != 0 && (wea != 0);
    wire write_b = enb && WB != 0 && (webwe != 0);
    wire [3:0] bytes_b = SDP_WRITE ? webwe : {2'b00, webwe[1:0]};
    wire [31:0] data_b = SDP_WRITE ? {dib, dia} : {16'd0, dib};
    wire [3:0] parity_b = SDP_WRITE ? {dipb, dipa} : {2'b00, dipb};
    reg [35:0] seen_a, seen_b;

    always @(posedge clka) begin
        if (ena) begin
            seen_a = RA != 0 ? word(RA, addra) : 36'd0;
            if (write_a) store(WRITE_WIDTH_A, addra, {2'b00, wea}, {16'd0, dia}, {2'b00, dipa});
            if (write_a && WRITE_MODE_A == 0 && RA != 0)
                seen_a = overlaid(RA, addra, seen_a, WRITE_WIDTH_A, {2'b00, wea}, {16'd0, dia}, {2'b00, dipa});
            if (rstrama) begin
                latch_a <= SRVAL_A;
                if (SDP_READ) latch_b <= SRVAL_B;
            end else if (RA != 0 && !(write_a && WRITE_MODE_A == 2)) begin
                latch_a <= {seen_a[33:32], seen_a[15:0]};
                if (SDP_READ) latch_b <= {seen_a[35:34], seen_a[31:16]};
            end
        end
        if (rstrega) reg_a <= SRVAL_A;
        else if (regcea) reg_a <= latch_a;
        if (SDP_READ) begin
            if (rstrega) reg_b <= SRVAL_B;
            else if (regcea) reg_b <= latch_b;
        end
    end

    always @(posedge clkb) begin
        if (enb) begin
            seen_b = (!SDP_READ && READ_WIDTH_B != 0) ? word(READ_WIDTH_B, addrb) : 36'd0;
            if (write_b) store(WB, addrb, bytes_b, data_b, parity_b);
            if (!SDP_READ && READ_WIDTH_B != 0) begin
                if (write_b && WRITE_MODE_B == 0)
                    seen_b = overlaid(READ_WIDTH_B, addrb, seen_b, WB, bytes_b, data_b, parity_b);
                if (rstramb) latch_b <= SRVAL_B;
                else if (!(write_b && WRITE_MODE_B == 2)) latch_b <= {seen_b[33:32], seen_b[15:0]};
            end
        end
        if (!SDP_READ) begin
            if (rstregb) reg_b <= SRVAL_B;
            else if (regceb) reg_b <= latch_b;
        end
    end

    assign {dopa, doa} = DOA_REG ? reg_a : latch_a;
    assign {dopb, dob} = (SDP_READ ? DOA_REG : DOB_REG) ? reg_b : latch_b;
endmodule

// DSP48E1 slice after UG479: input registers, pre-adder, 25 x 18 signed multiplier and the
// 48-bit adder/logic unit as one, two or four lanes, the pattern detector, carry outputs and the
// A/B cascade outputs. PCOUT equals P. Not modelled: the automatic reset on a pattern, rounding
// masks, and MULTSIGNIN, which joins two slices into a 96-bit accumulator.
module xc7_dsp48e1 #(
    parameter integer AREG = 1, BREG = 1,
    parameter CREG = 1, DREG = 1, ADREG = 1, MREG = 1, PREG = 1,
    parameter INMODEREG = 1, OPMODEREG = 1, ALUMODEREG = 1, CARRYINREG = 1, CARRYINSELREG = 1,
    parameter USE_DPORT = 0,
    parameter integer LANES = 1,
    parameter ACASC_FIRST = 0, BCASC_FIRST = 0,                 // the cascade output follows the first register
    parameter [47:0] PATTERN = 0, MASK = 0
) (
    input clk,
    input [29:0] a, input [17:0] b, input [47:0] c, input [24:0] d, input [47:0] pcin, input carrycascin,
    input [6:0] opmode, input [3:0] alumode, input [4:0] inmode, input [2:0] carryinsel, input carryin,
    input cea1, cea2, ceb1, ceb2, cec, ced, cead, cem, cep, cectrl, cealumode, ceinmode, cecarryin,
    input rsta, rstb, rstc, rstd, rstm, rstp, rstctrl, rstalumode, rstinmode, rstallcarryin,
    output [47:0] p, output [29:0] acout, output [17:0] bcout, output [3:0] carryout,
    output carrycascout, patterndetect, patternbdetect, overflow, underflow
);
    reg [29:0] a1 = 0, a2 = 0;
    reg [17:0] b1 = 0, b2 = 0;
    reg [47:0] cr = 0, pr = 0;
    reg [24:0] dr = 0, adr = 0;
    reg [42:0] mr = 0;
    reg [6:0] opr = 0;
    reg [3:0] alur = 0;
    reg [4:0] inr = 0;
    reg [2:0] selr = 0;
    reg cinr = 0, signr = 0, cascr = 0;

    wire [29:0] a_first = (AREG == 0) ? a : a1;
    wire [29:0] a_last = (AREG == 0) ? a : a2;
    wire [17:0] b_first = (BREG == 0) ? b : b1;
    wire [17:0] b_last = (BREG == 0) ? b : b2;
    wire [47:0] c_used = CREG ? cr : c;
    wire [24:0] d_used = DREG ? dr : d;
    wire [4:0] in_used = INMODEREG ? inr : inmode;
    wire [6:0] op_used = OPMODEREG ? opr : opmode;
    wire [3:0] alu_used = ALUMODEREG ? alur : alumode;
    wire [2:0] sel_used = CARRYINSELREG ? selr : carryinsel;

    wire [24:0] a_chosen = in_used[1] ? 25'd0 : (in_used[0] ? a_first[24:0] : a_last[24:0]);
    wire [24:0] d_gated = in_used[2] ? d_used : 25'd0;
    wire [24:0] sum_ad = in_used[3] ? d_gated - a_chosen : d_gated + a_chosen;
    wire [24:0] a_mult = USE_DPORT ? (ADREG ? adr : sum_ad) : a_chosen;
    wire [17:0] b_mult = in_used[4] ? b_first : b_last;
    wire [42:0] product = $signed(a_mult) * $signed(b_mult);
    wire sign = ~(a_mult[24] ^ b_mult[17]);
    wire [42:0] m_used = MREG ? mr : product;

    wire [47:0] x = op_used[1:0] == 2'd0 ? 48'd0 : op_used[1:0] == 2'd1 ? {{5{m_used[42]}}, m_used}
                  : op_used[1:0] == 2'd2 ? pr : {a_last, b_last};
    wire [47:0] y = op_used[3:2] == 2'd2 ? {48{1'b1}} : op_used[3:2] == 2'd3 ? c_used : 48'd0;
    wire [47:0] z = op_used[6:4] == 3'd1 ? pcin : (op_used[6:4] == 3'd2 || op_used[6:4] == 3'd4) ? pr
                  : op_used[6:4] == 3'd3 ? c_used : op_used[6:4] == 3'd5 ? {{17{pcin[47]}}, pcin[47:17]}
                  : op_used[6:4] == 3'd6 ? {{17{pr[47]}}, pr[47:17]} : 48'd0;
    wire cin_chosen = sel_used == 3'd0 ? (CARRYINREG ? cinr : carryin) : sel_used == 3'd1 ? ~pcin[47]
                    : sel_used == 3'd2 ? carrycascin : sel_used == 3'd4 ? cascr : sel_used == 3'd3 ? pcin[47] : sel_used == 3'd5 ? ~pr[47]
                    : sel_used == 3'd6 ? (MREG ? signr : sign) : sel_used == 3'd7 ? pr[47] : 1'b0;
    wire [47:0] z_used = alu_used[0] ? ~z : z;
    wire [47:0] parity = x ^ y ^ z_used;
    wire [47:0] majority = (x & y) | (x & z_used) | (y & z_used);
    wire [47:0] addend = alu_used[3] ? majority : parity;
    // Each lane adds on its own; the sum of partial carries does not cross into the next lane.
    wire [47:0] lane_start = LANES == 4 ? 48'h001001001001 : LANES == 2 ? 48'h000001000001 : 48'h000000000001;
    wire [47:0] carries = alu_used[2] ? 48'd0 : ({majority[46:0], 1'b0} & ~lane_start);
    wire first_in = (alu_used[3] | alu_used[2]) ? 1'b0 : cin_chosen;
    wire [47:0] total;
    wire [3:0] carry;                  // out of bits 11, 23, 35 and 47
    generate
        if (LANES == 4) begin : four
            genvar k;
            for (k = 0; k < 4; k = k + 1) begin : lane
                wire [13:0] sum = {2'b0, addend[12 * k +: 12]} + {2'b0, carries[12 * k +: 12]} + {13'd0, k == 0 && first_in};
                assign total[12 * k +: 12] = sum[11:0];
                assign carry[k] = sum[12] ^ (majority[12 * k + 11] & ~alu_used[2]);
            end
        end else if (LANES == 2) begin : two
            genvar k;
            for (k = 0; k < 2; k = k + 1) begin : lane
                wire [25:0] sum = {2'b0, addend[24 * k +: 24]} + {2'b0, carries[24 * k +: 24]} + {25'd0, k == 0 && first_in};
                assign total[24 * k +: 24] = sum[23:0];
                assign carry[2 * k + 1] = sum[24] ^ (majority[24 * k + 23] & ~alu_used[2]);
                assign carry[2 * k] = 1'b0;
            end
        end else begin : one
            wire [49:0] sum = {2'b0, addend} + {2'b0, carries} + {49'd0, first_in};
            assign total = sum[47:0];
            assign carry = {sum[48] ^ (majority[47] & ~alu_used[2]), 3'b000};
        end
    endgenerate
    wire [47:0] result = alu_used[1] ? ~total : total;
    wire [3:0] carry_out = alu_used[1:0] == 2'b11 ? ~carry : carry;
    wire hit = &(~(result ^ PATTERN) | MASK);
    wire opposite = &((result ^ PATTERN) | MASK);
    reg [3:0] carryr = 0;
    reg matchr = 0, oppr = 0, match_before = 0, opp_before = 0;
    always @(posedge clk) begin
        if (rsta) begin a1 <= 0; a2 <= 0; end
        else begin
            if (cea1) a1 <= a;
            if (cea2) a2 <= (AREG == 2) ? a1 : a;
        end
        if (rstb) begin b1 <= 0; b2 <= 0; end
        else begin
            if (ceb1) b1 <= b;
            if (ceb2) b2 <= (BREG == 2) ? b1 : b;
        end
        if (rstc) cr <= 0; else if (cec) cr <= c;
        if (rstd) begin dr <= 0; adr <= 0; end
        else begin
            if (ced) dr <= d;
            if (cead) adr <= sum_ad;
        end
        if (rstinmode) inr <= 0; else if (ceinmode) inr <= inmode;
        if (rstctrl) begin opr <= 0; selr <= 0; end
        else if (cectrl) begin opr <= opmode; selr <= carryinsel; end
        if (rstalumode) alur <= 0; else if (cealumode) alur <= alumode;
        if (rstm) mr <= 0; else if (cem) mr <= product;
        if (rstallcarryin) begin cinr <= 0; signr <= 0; end
        else begin
            if (cecarryin) cinr <= carryin;
            if (cem) signr <= sign;
        end
        if (rstp) begin
            pr <= 0; carryr <= 0; cascr <= 0; matchr <= 0; oppr <= 0; match_before <= 0; opp_before <= 0;
        end else if (cep) begin
            pr <= result; carryr <= carry_out; cascr <= carry[3]; matchr <= hit; oppr <= opposite;
            match_before <= PREG ? matchr : hit; opp_before <= PREG ? oppr : opposite;
        end
    end

    assign p = PREG ? pr : result;
    assign carryout = PREG ? carryr : carry_out;
    assign carrycascout = PREG ? cascr : carry[3];
    assign patterndetect = PREG ? matchr : hit;
    assign patternbdetect = PREG ? oppr : opposite;
    assign overflow = match_before & ~patterndetect & ~patternbdetect;
    assign underflow = opp_before & ~patterndetect & ~patternbdetect;
    assign acout = (AREG == 2 && ACASC_FIRST) ? a1 : a_last;
    assign bcout = (BREG == 2 && BCASC_FIRST) ? b1 : b_last;
endmodule

// BUFGCTRL, BUFGCE, BUFGMUX and BUFHCE after UG472: a clock is let through or cut only while it rests
// at its idle level. A clock that takes over from the other must first go to its idle level once more, so that
// the pause between the two is never shorter than half a period.
module xc7_bufgctrl #(parameter INIT_OUT = 0, PRESELECT_I0 = 0, PRESELECT_I1 = 0) (
    input i0, i1, ce0, s0, ce1, s1, ignore0, ignore1,
    output o
);
    // Each side waits for the other: a loop by design.
    /* verilator lint_off UNOPTFLAT */
    reg on0 = PRESELECT_I0, on1 = PRESELECT_I1;
    /* verilator lint_on UNOPTFLAT */
    wire rest = INIT_OUT;
    wire ask0 = ce0 & s0, ask1 = ce1 & s1 & ~ask0;
    wire idle0 = i0 == rest, idle1 = i1 == rest;
    reg free0 = 1, free1 = 1;
    always @(posedge idle0 or posedge on1) if (on1) free0 <= 0; else free0 <= 1;
    always @(posedge idle1 or posedge on0) if (on0) free1 <= 0; else free1 <= 1;
    always_latch if (idle0 || ignore0) on0 = ask0 & ~on1 & (free0 | ignore0);
    always_latch if (idle1 || ignore1) on1 = ask1 & ~on0 & (free1 | ignore1);
    assign o = on0 ? i0 : on1 ? i1 : rest;
endmodule

// BUFR: the regional clock buffer with its divider. An odd ratio is high for the shorter part.
module xc7_bufr #(parameter integer DIVIDE = 1) (input i, ce, clr, output o);
    generate if (DIVIDE == 1) begin : gate
        reg on = 0;
        always_latch if (clr) on = 0; else if (!i) on = ce;
        assign o = i & on;
    end else begin : divider
        reg [2:0] count = 0;
        reg q = 0;
        always @(posedge i or posedge clr)
            if (clr) begin count <= 0; q <= 0; end
            else if (ce) begin
                count <= count == DIVIDE - 1 ? 0 : count + 1;
                q <= count < DIVIDE / 2;
            end
        assign o = q;
    end endgenerate
endmodule

// OSERDESE2 after UG471: D1 leaves first. A word taken on a rising CLKDIV starts on the next CLK edge.
module xc7_oserdes #(parameter integer WIDTH = 8, parameter DDR = 1, INIT = 0, SRVAL = 0) (
    input clk, clkdiv, oce, rst,
    input [WIDTH-1:0] d,
    output oq
);
    reg [WIDTH-1:0] word = 0, shift = 0;
    reg turn = 0, seen = 0, rise = INIT, late = INIT, fall = INIT;
    always @(posedge clkdiv)
        if (rst) word <= 0;
        else begin word <= d; turn <= ~turn; end
    always @(posedge clk)
        if (rst) begin rise <= SRVAL; late <= SRVAL; shift <= {WIDTH{SRVAL != 0}}; seen <= turn; end
        else if (oce) begin
            if (turn != seen) begin seen <= turn; shift <= word; end
            else shift <= DDR ? shift >> 2 : shift >> 1;
            rise <= shift[0];
            late <= DDR ? shift[1] : shift[0];
        end
    always @(negedge clk) fall <= late;
    assign oq = (clk || !DDR) ? rise : fall;
endmodule

// ISERDESE2 in networking mode after UG471: the bit received last is on Q1 (bit 0 here), the word appears on
// the second CLKDIV edge. BITSLIP turns a single-rate word left by one, a double-rate word right by one and left
// by three in turn. Which bit a word starts with before any BITSLIP depends on delays this model does not have.
module xc7_iserdes #(parameter integer WIDTH = 8, parameter DDR = 1) (
    input clk, clkdiv, ce, rst, bitslip, d,
    output reg [13:0] q
);
    reg [2*WIDTH:0] past = 0;
    reg rise = 0, fall = 0, odd = 0;
    reg [3:0] slip = 0;
    reg [WIDTH-1:0] word = 0;
    initial q = 0;
    wire [3:0] back = slip == 0 ? 4'd0 : WIDTH - slip;
    wire [4:0] moved = slip + (!DDR ? 5'd1 : odd ? 5'd3 : WIDTH - 1);
    always @(negedge clk) if (rst) fall <= 0; else if (ce) fall <= d;
    always @(posedge clk)
        if (rst) begin rise <= 0; past <= 0; end
        else if (ce) begin
            rise <= d;
            past <= DDR ? {past[2*WIDTH-2:0], rise, fall} : {past[2*WIDTH-1:0], d};
        end
    always @(posedge clkdiv)
        if (rst) begin word <= 0; q <= 0; slip <= 0; odd <= 0; end
        else begin
            word <= past[back +: WIDTH];
            q <= 0;
            q[WIDTH-1:0] <= word;
            if (bitslip) begin slip <= moved >= WIDTH ? moved - WIDTH : moved; odd <= ~odd; end
        end
endmodule

// The tap counter of an IDELAYE2: KIND 0 fixed, 1 variable, 2 loadable. The delay itself is not modelled.
module xc7_idelay_count #(parameter integer KIND = 0, parameter [4:0] VALUE = 0) (
    input c, ce, inc, ld, regrst,
    input [4:0] cntvaluein,
    output reg [4:0] count
);
    initial count = VALUE;
    always @(posedge c)
        if (KIND != 0) begin
            if (ld) count <= KIND == 2 ? cntvaluein : VALUE;
            else if (ce) count <= inc ? count + 5'd1 : count - 5'd1;
        end
endmodule

// Clock synthesiser standing for PLLE2_ADV and MMCME2_ADV, for simulators that keep time.
// It measures the input period and makes each output from the voltage-controlled
// oscillator period, input period x DIVCLK / MULT. Per output, eight bits each: DIVIDE
// (0 = unused), HIGH2 (high time in half oscillator periods), and ten bits of PHASE8
// (start delay in eighths of an oscillator period). Output 6 is the feedback clock.
// Lock comes after LOCK_CYCLES input cycles, far sooner than on silicon; jitter, the
// loop filter and dynamic reconfiguration are not modelled. A simulator without time
// cannot run this model: the reader then writes plain dividers instead.
`ifndef VERILATOR
`timescale 1ns/1ps
module xc7_clock_synth #(
    parameter integer MULT = 1, DIVCLK = 1, LOCK_CYCLES = 8,
    parameter [55:0] DIVIDE = 0, HIGH2 = 0,
    parameter [69:0] PHASE8 = 0
) (
    input clkin, rst,
    output [6:0] clkout,
    output reg locked
);
    realtime last, period, vco;
    integer seen;
    reg run;
    initial begin last = 0; period = 0; vco = 0; seen = 0; run = 0; locked = 0; end
    always @(posedge clkin or posedge rst)
        if (rst) begin seen = 0; run = 0; locked <= 0; last = 0; end
        else begin
            if (last > 0) period = $realtime - last;
            last = $realtime;
            seen = seen + 1;
            if (seen == LOCK_CYCLES) begin vco = period * DIVCLK / MULT; run = 1; locked <= 1; end
        end
    genvar k;
    generate for (k = 0; k < 7; k = k + 1) begin : out
        reg q = 0;
        assign clkout[k] = q;
        if (DIVIDE[8 * k +: 8] != 0) begin : used
            always @(posedge run) begin : make
                #(PHASE8[10 * k +: 10] * vco / 8.0);
                while (run) begin
                    q = 1; #(HIGH2[8 * k +: 8] * vco / 2.0);
                    q = 0; #((2 * DIVIDE[8 * k +: 8] - HIGH2[8 * k +: 8]) * vco / 2.0);
                end
            end
            always @(negedge run) begin disable make; q = 0; end
        end
    end endgenerate
endmodule
`endif
