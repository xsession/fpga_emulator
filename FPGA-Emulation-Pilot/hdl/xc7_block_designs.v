// Test designs for the 7-series hard blocks the image reader in xilinx/xray.py models.
// Each was built with Yosys synth_xilinx -arch xc7 and nextpnr-xilinx for the XC7A35T;
// tools/xc7_block_cases.py lists the pads and makes the test vectors.

// Block RAM primitive: write-first port with an output register, no-change port, byte
// enables, resets and initial values.
module prim(input clk, input [6:0] aa, input [7:0] ab, input [7:0] din, input [1:0] wea, input web, input ena, enb, rsta, rstb, regce, rstreg,
            output [17:0] qa, output [8:0] qb);
  wire [15:0] doa, dob; wire [1:0] dopa, dopb;
  RAMB18E1 #(.RAM_MODE("TDP"), .READ_WIDTH_A(18), .WRITE_WIDTH_A(18), .WRITE_MODE_A("WRITE_FIRST"), .DOA_REG(1),
             .READ_WIDTH_B(9), .WRITE_WIDTH_B(9), .WRITE_MODE_B("NO_CHANGE"), .DOB_REG(0),
             .INIT_A(18'h12345), .SRVAL_A(18'h2abcd), .INIT_B(18'h00155), .SRVAL_B(18'h000aa),
             .INIT_00(256'h0123456789abcdef_fedcba9876543210_0f1e2d3c4b5a6978_8796a5b4c3d2e1f0),
             .INIT_07(256'hdeadbeefcafef00d_0123456789abcdef_5555aaaa3333cccc_0ff0f00f12345678),
             .INITP_00(256'h00ff00ff00ff00ff_0f0f0f0f0f0f0f0f_3333333333333333_5555555555555555))
    ram (.CLKARDCLK(clk), .CLKBWRCLK(clk), .ENARDEN(ena), .ENBWREN(enb), .REGCEAREGCE(regce), .REGCEB(1'b1),
         .RSTRAMARSTRAM(rsta), .RSTRAMB(rstb), .RSTREGARSTREG(rstreg), .RSTREGB(1'b0),
         .ADDRARDADDR({3'b000, aa, 4'b1111}), .ADDRBWRADDR({3'b000, ab, 3'b111}), .DIADI({din, ~din}), .DIBDI({8'h00, din ^ 8'h3c}),
         .DIPADIP({din[0], din[7]}), .DIPBDIP({1'b0, din[4]}), .WEA(wea), .WEBWE({2'b00, web, web}),
         .DOADO(doa), .DOBDO(dob), .DOPADOP(dopa), .DOPBDOP(dopb));
  assign qa = {dopa, doa};
  assign qb = {dopb[0], dob[7:0]};
endmodule

// Block RAM shapes inferred from arrays.
module shapes(input clk, input [12:0] addr, input turn, input [7:0] din, input [3:0] we, input en,
              output [7:0] o1, output [7:0] o2, output [7:0] o3, output [7:0] o45);
  wire [12:0] addr2 = {addr[5:0], addr[12:6]} ^ {13{turn}};
  wire [7:0] o4, o5;
  assign o45 = o4 ^ o5;
  integer i;
  wire [35:0] wide = {din, ~din, din ^ 8'h5a, din[3:0], din};
  // 1: true dual port 1024 x 18, port A read-first, port B write-first
  reg [17:0] m1 [0:1023]; reg [17:0] q1a, q1b;
  initial for (i = 0; i < 1024; i = i + 1) m1[i] = i * 18'h2f1 + 18'h155;
  always @(posedge clk) begin if (we[0]) m1[addr[9:0]] <= wide[17:0]; q1a <= m1[addr[9:0]]; end
  always @(posedge clk) begin if (we[1]) begin m1[addr2[9:0]] <= ~wide[17:0]; q1b <= ~wide[17:0]; end else q1b <= m1[addr2[9:0]]; end
  assign o1 = q1a[7:0] ^ q1a[15:8] ^ {6'd0, q1a[17:16]} ^ q1b[8:1] ^ {q1b[17:11], q1b[0]} ^ {6'd0, q1b[10:9]};
  // 2: simple dual port 512 x 36 with an output register and read enable
  reg [35:0] m2 [0:511]; reg [35:0] q2, r2;
  initial for (i = 0; i < 512; i = i + 1) m2[i] = {i[3:0], i[8:0] * 23'h3771, i[8:0]};
  always @(posedge clk) begin if (we[2]) m2[addr[8:0]] <= wide; if (en) q2 <= m2[addr2[8:0]]; r2 <= q2; end
  assign o2 = r2[7:0] ^ r2[15:8] ^ r2[23:16] ^ r2[31:24] ^ {4'd0, r2[35:32]};
  // 3: 2048 x 18, a full RAMB36
  reg [17:0] m3 [0:2047]; reg [17:0] q3;
  initial for (i = 0; i < 2048; i = i + 1) m3[i] = i * 18'h1d3 ^ 18'h2aaaa;
  always @(posedge clk) begin if (we[3]) m3[addr[10:0]] <= wide[20:3]; q3 <= m3[addr2[10:0]]; end
  assign o3 = q3[7:0] ^ q3[15:8] ^ {6'd0, q3[17:16]};
  // 4: 8192 x 4, a RAMB36 four bits wide
  reg [3:0] m4 [0:8191]; reg [3:0] q4;
  integer j;
  initial for (j = 0; j < 8; j = j + 1) for (i = 0; i < 1024; i = i + 1) m4[j * 1024 + i] = i ^ (i >> 5) ^ j;
  always @(posedge clk) begin if (we[0] & we[3]) m4[addr] <= din[3:0]; q4 <= m4[addr2]; end
  assign o4 = {4'd0, q4};
  // 5: 2048 x 9
  reg [8:0] m5 [0:2047]; reg [8:0] q5;
  initial for (i = 0; i < 2048; i = i + 1) m5[i] = i * 9'h47 + 9'h3;
  always @(posedge clk) begin if (we[1] & we[2]) m5[addr[10:0]] <= {din[0], din}; q5 <= m5[addr2[10:0]]; end
  assign o5 = q5[7:0] ^ {7'd0, q5[8]};
endmodule

// Distributed RAM and shift register shapes.
module lutmem(input clk, input [7:0] a, input [5:0] b, input [3:0] din, input we, input ce,
            output [3:0] o1, output [3:0] o2, output [3:0] o3, output [3:0] o4, output [1:0] o5);
  integer i;
  reg [3:0] m1 [0:31]; initial for (i = 0; i < 32; i = i + 1) m1[i] = i * 5 + 3;          // 32 x 4, two read ports
  always @(posedge clk) if (we) m1[a[4:0]] <= din;
  assign o1 = m1[b[4:0]] ^ m1[a[4:0]];
  reg [3:0] m2 [0:63]; initial for (i = 0; i < 64; i = i + 1) m2[i] = i * 7 + 1;          // 64 x 4, dual port
  always @(posedge clk) if (we & ce) m2[a[5:0]] <= ~din;
  assign o2 = m2[b];
  reg [1:0] m3 [0:127]; initial for (i = 0; i < 128; i = i + 1) m3[i] = i ^ (i >> 3);     // 128 x 2
  always @(posedge clk) if (we) m3[a[6:0]] <= din[1:0];
  assign o3 = {m3[a[6:0]], m3[{b, a[7]}]};
  reg [19:0] s1 = 20'hc35a7; always @(posedge clk) if (ce) s1 <= {s1[18:0], din[0]};      // fixed tap shift register
  reg [11:0] s2 = 12'h9d3; always @(posedge clk) s2 <= {s2[10:0], din[1]};
  reg [31:0] s3 = 32'h8badf00d; always @(posedge clk) if (ce) s3 <= {s3[30:0], din[2]};  // addressable taps
  reg [39:0] s4 = 40'h12_3456_789a; always @(posedge clk) s4 <= {s4[38:0], din[3]};       // longer than one LUT
  assign o4 = {s4[39], s3[a[4:0]], s2[11], s1[19]};
  reg [15:0] s5 = 16'h4c1d; always @(posedge clk) if (we) s5 <= {s5[14:0], din[0] ^ din[3]};
  assign o5 = {s5[b[3:0]], s5[15]};
endmodule

// Tristate and bidirectional pads.
module tri_pads(input clk, input [3:0] d, input [1:0] oe, inout [3:0] io, output [3:0] back, output t_only);
  reg [3:0] r = 0;
  always @(posedge clk) r <= d;
  assign io[1:0] = oe[0] ? d[1:0] : 2'bzz;
  assign io[3:2] = oe[1] ? r[3:2] : 2'bzz;
  assign back = io ^ {4{oe[0]}};
  assign t_only = oe[1] ? 1'bz : d[0];
endmodule

// Double data rate pad registers.
module ddr(input clk, input [1:0] d, input ce, input rst, input [1:0] pin, output [1:0] q, output [3:0] cap, output rq);
  reg r = 0; always @(posedge clk) r <= rst ? 1'b0 : ~r; assign rq = r;
  ODDR #(.DDR_CLK_EDGE("SAME_EDGE"), .INIT(1'b0), .SRTYPE("SYNC")) o0 (.Q(q[0]), .C(clk), .CE(ce), .D1(d[0]), .D2(d[1]), .R(1'b0), .S(1'b0));
  ODDR #(.DDR_CLK_EDGE("OPPOSITE_EDGE"), .INIT(1'b1), .SRTYPE("ASYNC")) o1 (.Q(q[1]), .C(clk), .CE(1'b1), .D1(d[1]), .D2(~d[0]), .R(1'b0), .S(1'b0));
  IDDR #(.DDR_CLK_EDGE("SAME_EDGE_PIPELINED"), .INIT_Q1(1'b0), .INIT_Q2(1'b1), .SRTYPE("SYNC")) i0 (.Q1(cap[0]), .Q2(cap[1]), .C(clk), .CE(ce), .D(pin[0]), .R(1'b0), .S(1'b0));
  IDDR #(.DDR_CLK_EDGE("OPPOSITE_EDGE"), .INIT_Q1(1'b1), .INIT_Q2(1'b0), .SRTYPE("ASYNC")) i1 (.Q1(cap[2]), .Q2(cap[3]), .C(clk), .CE(1'b1), .D(pin[1]), .R(1'b0), .S(1'b0));
endmodule

// DSP slices: pre-adder, multiply, accumulate, add and subtract, with a cascade into a second slice.
module dspp(input clk, input [7:0] a, input [7:0] b, input [3:0] c, input [1:0] op, input sub, input [2:0] inm, input ce, input rst, input cin,
            output [15:0] p1, output [15:0] p2);
  wire [47:0] P1, PC1, P2;
  wire [6:0] opmode = op == 0 ? 7'b0000101 : op == 1 ? 7'b0100101 : op == 2 ? 7'b0110101 : 7'b0110011;
  DSP48E1 #(.AREG(2), .ACASCREG(2), .BREG(2), .BCASCREG(2), .CREG(1), .DREG(1), .ADREG(1), .MREG(1), .PREG(1), .INMODEREG(1), .OPMODEREG(1), .ALUMODEREG(1),
            .CARRYINREG(1), .CARRYINSELREG(0), .USE_DPORT("TRUE"), .USE_MULT("DYNAMIC")) u1 (
    .CLK(clk), .A({{6{a[7]}}, a, b, a}), .B({b, c, a[5:0]}), .C({{12{c[3]}}, c, a, b, c, a, b}), .D({{5{b[7]}}, b, c, a}),
    .OPMODE(opmode), .ALUMODE({2'b00, sub, sub}), .INMODE({inm[2], 1'b0, inm[1], 1'b0, inm[0]}), .CARRYINSEL(3'b000), .CARRYIN(cin),
    .CEA1(ce), .CEA2(1'b1), .CEB1(1'b1), .CEB2(ce), .CEC(ce), .CED(1'b1), .CEAD(ce), .CEM(1'b1), .CEP(ce), .CECTRL(1'b1), .CEALUMODE(1'b1), .CEINMODE(1'b1), .CECARRYIN(1'b1),
    .RSTA(rst), .RSTB(1'b0), .RSTC(rst), .RSTD(1'b0), .RSTM(1'b0), .RSTP(rst), .RSTCTRL(1'b0), .RSTALUMODE(1'b0), .RSTINMODE(1'b0), .RSTALLCARRYIN(rst),
    .ACIN(30'd0), .BCIN(18'd0), .PCIN(48'd0), .CARRYCASCIN(1'b0), .MULTSIGNIN(1'b0), .P(P1), .PCOUT(PC1));
  DSP48E1 #(.AREG(1), .ACASCREG(1), .BREG(0), .BCASCREG(0), .CREG(0), .DREG(0), .ADREG(0), .MREG(0), .PREG(1), .INMODEREG(0), .OPMODEREG(0), .ALUMODEREG(0),
            .CARRYINREG(0), .CARRYINSELREG(0), .USE_DPORT("FALSE"), .USE_MULT("MULTIPLY")) u2 (
    .CLK(clk), .A({{9{b[7]}}, b, a, c, 1'b1}), .B({a, b, c[1:0]}), .C(48'd0), .D(25'd0),
    .OPMODE(7'b0010101), .ALUMODE(4'b0000), .INMODE(5'b00000), .CARRYINSEL(3'b000), .CARRYIN(1'b0),
    .CEA1(1'b0), .CEA2(ce), .CEB1(1'b0), .CEB2(1'b0), .CEC(1'b0), .CED(1'b0), .CEAD(1'b0), .CEM(1'b0), .CEP(1'b1), .CECTRL(1'b0), .CEALUMODE(1'b0), .CEINMODE(1'b0), .CECARRYIN(1'b0),
    .RSTA(1'b0), .RSTB(1'b0), .RSTC(1'b0), .RSTD(1'b0), .RSTM(1'b0), .RSTP(rst), .RSTCTRL(1'b0), .RSTALUMODE(1'b0), .RSTINMODE(1'b0), .RSTALLCARRYIN(1'b0),
    .ACIN(30'd0), .BCIN(18'd0), .PCIN(PC1), .CARRYCASCIN(1'b0), .MULTSIGNIN(1'b0), .P(P2));
  assign p1 = P1[47:32] ^ P1[31:16] ^ P1[15:0];
  assign p2 = P2[47:32] ^ P2[31:16] ^ P2[15:0];
endmodule

// PLL whose outputs are the input clock and even divisions of it, so no simulated time is needed.
module pllsync(input clk, input rst, input [1:0] d, output [3:0] c0, output [3:0] c1, output [3:0] c2, output locked);
  wire fb, o0, o1, o2, g0, g1, g2;
  PLLE2_ADV #(.CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT(8), .DIVCLK_DIVIDE(1), .CLKOUT0_DIVIDE(8), .CLKOUT1_DIVIDE(16), .CLKOUT2_DIVIDE(32),
              .COMPENSATION("INTERNAL"), .BANDWIDTH("OPTIMIZED")) u (
    .CLKIN1(clk), .CLKIN2(1'b0), .CLKINSEL(1'b1), .CLKFBIN(fb), .CLKFBOUT(fb), .CLKOUT0(o0), .CLKOUT1(o1), .CLKOUT2(o2), .LOCKED(locked),
    .RST(rst), .PWRDWN(1'b0), .DCLK(1'b0), .DEN(1'b0), .DWE(1'b0), .DADDR(7'd0), .DI(16'd0));
  BUFG b0(.I(o0), .O(g0)); BUFG b1(.I(o1), .O(g1)); BUFG b2(.I(o2), .O(g2));
  reg [3:0] r0 = 0, r1 = 0, r2 = 0;
  always @(posedge g0) r0 <= r0 + {2'b0, d} + 1;
  always @(posedge g1) r1 <= r1 + {2'b0, d} + 1;
  always @(posedge g2) r2 <= r2 + {2'b0, d} + 1;
  assign c0 = r0, c1 = r1, c2 = r2;
endmodule

// PLL and MMCM with multiplied and shifted outputs; these need a simulator that keeps time.
module pll(input clk, input rst, input [1:0] d, output [3:0] c0, output [3:0] c1, output [3:0] c2, output locked);
  wire fb, o0, o1, o2, g0, g1, g2;
  PLLE2_ADV #(.CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT(8), .DIVCLK_DIVIDE(1), .CLKOUT0_DIVIDE(8), .CLKOUT1_DIVIDE(16), .CLKOUT2_DIVIDE(4), .CLKOUT2_PHASE(90.0),
              .COMPENSATION("INTERNAL"), .BANDWIDTH("OPTIMIZED")) u (
    .CLKIN1(clk), .CLKIN2(1'b0), .CLKINSEL(1'b1), .CLKFBIN(fb), .CLKFBOUT(fb), .CLKOUT0(o0), .CLKOUT1(o1), .CLKOUT2(o2), .LOCKED(locked),
    .RST(rst), .PWRDWN(1'b0), .DCLK(1'b0), .DEN(1'b0), .DWE(1'b0), .DADDR(7'd0), .DI(16'd0));
  BUFG b0(.I(o0), .O(g0)); BUFG b1(.I(o1), .O(g1)); BUFG b2(.I(o2), .O(g2));
  reg [3:0] r0 = 0, r1 = 0, r2 = 0;
  always @(posedge g0) r0 <= r0 + {2'b0, d} + 1;
  always @(posedge g1) r1 <= r1 + {2'b0, d} + 1;
  always @(posedge g2) r2 <= r2 + {2'b0, d} + 1;
  assign c0 = r0, c1 = r1, c2 = r2;
endmodule

module mmcm(input clk, input rst, input [1:0] d, output [3:0] c0, output [3:0] c1, output [3:0] c2, output locked);
  wire fb, o0, o1, o2, g0, g1, g2;
  MMCME2_ADV #(.CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT_F(10.0), .DIVCLK_DIVIDE(1), .CLKOUT0_DIVIDE_F(10.0), .CLKOUT1_DIVIDE(40), .CLKOUT2_DIVIDE(5), .CLKOUT2_PHASE(180.0),
              .COMPENSATION("INTERNAL"), .BANDWIDTH("OPTIMIZED")) u (
    .CLKIN1(clk), .CLKIN2(1'b0), .CLKINSEL(1'b1), .CLKFBIN(fb), .CLKFBOUT(fb), .CLKOUT0(o0), .CLKOUT1(o1), .CLKOUT2(o2), .LOCKED(locked),
    .RST(rst), .PWRDWN(1'b0), .DCLK(1'b0), .DEN(1'b0), .DWE(1'b0), .DADDR(7'd0), .DI(16'd0), .PSCLK(1'b0), .PSEN(1'b0), .PSINCDEC(1'b0));
  BUFG b0(.I(o0), .O(g0)); BUFG b1(.I(o1), .O(g1)); BUFG b2(.I(o2), .O(g2));
  reg [3:0] r0 = 0, r1 = 0, r2 = 0;
  always @(posedge g0) r0 <= r0 + {2'b0, d} + 1;
  always @(posedge g1) r1 <= r1 + {2'b0, d} + 1;
  always @(posedge g2) r2 <= r2 + {2'b0, d} + 1;
  assign c0 = r0, c1 = r1, c2 = r2;
endmodule

// Three 32-stage shift registers chained through the MC31 outputs of one slice.
module chain(input clk, input din, input ce, input [4:0] a, output [2:0] q);
  wire c1, c2;
  SRLC32E #(.INIT(32'h8badf00d)) s1 (.CLK(clk), .CE(ce), .D(din), .A(5'd31), .Q(q[0]), .Q31(c1));
  SRLC32E #(.INIT(32'h12345678)) s2 (.CLK(clk), .CE(ce), .D(c1), .A(a), .Q(q[1]), .Q31(c2));
  SRLC32E #(.INIT(32'hfeedc0de)) s3 (.CLK(clk), .CE(ce), .D(c2), .A(a ^ 5'h15), .Q(q[2]), .Q31());
endmodule

// Latches. nextpnr-xilinx cannot place them, so the image is built with the registers LATCH_FF selects and
// tools/xc7_block_cases.py switches their slices over to latches (the LATCH bit, and the gate inverter).
module latches(input clk, input g, input [3:0] d, input ge, input clr, output [3:0] q, output reg r = 0);
`ifdef LATCH_FF
  (* BEL="SLICE_X4Y110/AFF" *) FDCE #(.INIT(1'b1)) a(.Q(q[0]), .D(d[0]), .C(g), .CE(ge), .CLR(clr));
  (* BEL="SLICE_X4Y111/BFF" *) FDPE #(.INIT(1'b0)) b(.Q(q[1]), .D(d[1]), .C(g), .CE(ge), .PRE(clr));
  (* BEL="SLICE_X4Y112/CFF" *) FDCE #(.INIT(1'b0), .IS_C_INVERTED(1'b1)) c(.Q(q[2]), .D(d[2]), .C(g), .CE(1'b1), .CLR(1'b0));
  (* BEL="SLICE_X4Y113/DFF" *) FDPE #(.INIT(1'b1)) e(.Q(q[3]), .D(d[3]), .C(g), .CE(1'b1), .PRE(clr));
`else
  reg [3:0] l = 4'b1001;
  always_latch if (clr) l[0] = 0; else if (g & ge) l[0] = d[0];
  always_latch if (clr) l[1] = 1; else if (g & ge) l[1] = d[1];
  always_latch if (!g) l[2] = d[2];
  always_latch if (clr) l[3] = 1; else if (g) l[3] = d[3];
  assign q = l;
`endif
  always @(posedge clk) r <= ^d;
endmodule

// Registers on the falling edge, with synchronous and asynchronous reset.
module negclk(input clk, input [3:0] d, input rst, output reg [3:0] q = 4'h5);
  always @(negedge clk) if (rst) q[1:0] <= 2'b10; else q[1:0] <= d[1:0];
  always @(negedge clk or posedge rst) if (rst) q[3:2] <= 2'b10; else q[3:2] <= d[3:2];
endmodule

// Clock buffers that switch and gate: BUFGMUX, BUFGCE, BUFGCTRL. (nextpnr-xilinx drops the enable of a BUFHCE.)
module gates(input clk, input clk2, input s, input ce, input [3:0] d,
             output reg [3:0] q0 = 0, output reg [3:0] q1 = 0, output reg [3:0] q2 = 0);
  wire m, g, h;
  BUFGMUX mux(.O(m), .I0(clk), .I1(clk2), .S(s));
  BUFGCE gate(.O(g), .I(clk), .CE(ce));
  BUFGCTRL ctl(.O(h), .I0(clk), .I1(clk2), .S0(~s), .S1(s), .CE0(ce), .CE1(1'b1), .IGNORE0(1'b0), .IGNORE1(1'b0));
  always @(posedge m) q0 <= q0 + d;
  always @(posedge g) q1 <= q1 + d;
  always @(posedge h) q2 <= q2 + d;
endmodule

// The regional clock buffer divides by four.
module rclk(input clk, input ce, input clr, input [3:0] d, output reg [3:0] q = 0);
  wire h; BUFR #(.BUFR_DIVIDE("4")) r(.O(h), .I(clk), .CE(ce), .CLR(clr));
  always @(posedge h) q <= q + d;
endmodule

// DSP48E1 as four adders with carry outputs; a second slice takes A and B over the cascade, multiplies
// them and compares the product with a pattern.
module lanes(input clk, input [7:0] a, b, input [3:0] c, input ce, input sub, output [3:0] co, output pd, pbd, output [11:0] p1, p2);
  wire [47:0] p, r; wire [29:0] ac; wire [17:0] bc;
  DSP48E1 #(.USE_SIMD("FOUR12"), .USE_MULT("NONE"), .AREG(2), .BREG(2), .ACASCREG(1), .BCASCREG(2), .MREG(0)) s(
    .CLK(clk), .A({a, b, 14'h1234}), .B({b, a, 2'b01}), .C({4{c, a}}), .D(25'd0), .OPMODE(7'b0110011), .ALUMODE({2'b00, sub, sub}), .INMODE(5'd0),
    .CARRYIN(1'b0), .CARRYINSEL(3'd0), .P(p), .CARRYOUT(co), .ACOUT(ac), .BCOUT(bc), .CEA1(1'b1), .CEA2(ce), .CEB1(1'b1), .CEB2(ce), .CEC(1'b1), .CED(1'b0),
    .CEAD(1'b0), .CEM(1'b0), .CEP(1'b1), .CECTRL(1'b1), .CEALUMODE(1'b1), .CEINMODE(1'b1), .CECARRYIN(1'b1), .RSTA(1'b0), .RSTB(1'b0), .RSTC(1'b0),
    .RSTD(1'b0), .RSTM(1'b0), .RSTP(1'b0), .RSTCTRL(1'b0), .RSTALUMODE(1'b0), .RSTINMODE(1'b0), .RSTALLCARRYIN(1'b0));
  DSP48E1 #(.A_INPUT("CASCADE"), .B_INPUT("CASCADE"), .USE_PATTERN_DETECT("PATDET"), .PATTERN(48'h5), .MASK(48'hfffffffffff8)) t(
    .CLK(clk), .ACIN(ac), .BCIN(bc), .A(30'd0), .B(18'd0), .C(48'd0), .D(25'd0), .OPMODE(7'b0000101), .ALUMODE(4'd0), .INMODE(5'd0),
    .CARRYIN(1'b0), .CARRYINSEL(3'd0), .P(r), .PATTERNDETECT(pd), .PATTERNBDETECT(pbd), .CEA1(1'b1), .CEA2(1'b1), .CEB1(1'b1), .CEB2(1'b1), .CEC(1'b1), .CED(1'b0),
    .CEAD(1'b0), .CEM(1'b1), .CEP(1'b1), .CECTRL(1'b1), .CEALUMODE(1'b1), .CEINMODE(1'b1), .CECARRYIN(1'b1), .RSTA(1'b0), .RSTB(1'b0), .RSTC(1'b0),
    .RSTD(1'b0), .RSTM(1'b0), .RSTP(1'b0), .RSTCTRL(1'b0), .RSTALUMODE(1'b0), .RSTINMODE(1'b0), .RSTALLCARRYIN(1'b0));
  assign p1 = p[47:36] ^ p[23:12], p2 = r[11:0];
endmodule

// Serialisers and deserialisers: four bits single rate behind an input delay, eight bits double rate.
module serdes(input clk, input clkdiv, input rst, input [7:0] d, input [1:0] pin, input slip, output [1:0] q, output [11:0] r);
  OSERDESE2 #(.DATA_RATE_OQ("SDR"), .DATA_RATE_TQ("SDR"), .DATA_WIDTH(4), .TRISTATE_WIDTH(1), .SERDES_MODE("MASTER"), .INIT_OQ(1'b1), .SRVAL_OQ(1'b1)) o4(
    .OQ(q[0]), .CLK(clk), .CLKDIV(clkdiv), .D1(d[0]), .D2(d[1]), .D3(d[2]), .D4(d[3]), .OCE(1'b1), .RST(rst), .TCE(1'b0), .T1(1'b0));
  OSERDESE2 #(.DATA_RATE_OQ("DDR"), .DATA_RATE_TQ("SDR"), .DATA_WIDTH(8), .TRISTATE_WIDTH(1), .SERDES_MODE("MASTER")) o8(
    .OQ(q[1]), .CLK(clk), .CLKDIV(clkdiv), .D1(d[0]), .D2(d[1]), .D3(d[2]), .D4(d[3]), .D5(d[4]), .D6(d[5]), .D7(d[6]), .D8(d[7]),
    .OCE(1'b1), .RST(rst), .TCE(1'b0), .T1(1'b0));
  wire late; IDELAYE2 #(.IDELAY_TYPE("FIXED"), .IDELAY_VALUE(3)) wait_(.IDATAIN(pin[0]), .DATAOUT(late));
  ISERDESE2 #(.DATA_RATE("SDR"), .DATA_WIDTH(4), .INTERFACE_TYPE("NETWORKING"), .IOBDELAY("IFD"), .SERDES_MODE("MASTER"), .NUM_CE(1)) i4(
    .Q1(r[0]), .Q2(r[1]), .Q3(r[2]), .Q4(r[3]), .DDLY(late), .CLK(clk), .CLKB(~clk), .CLKDIV(clkdiv), .CE1(1'b1), .CE2(1'b1), .RST(rst), .BITSLIP(slip));
  ISERDESE2 #(.DATA_RATE("DDR"), .DATA_WIDTH(8), .INTERFACE_TYPE("NETWORKING"), .IOBDELAY("NONE"), .SERDES_MODE("MASTER"), .NUM_CE(1)) i8(
    .Q1(r[4]), .Q2(r[5]), .Q3(r[6]), .Q4(r[7]), .Q5(r[8]), .Q6(r[9]), .Q7(r[10]), .Q8(r[11]), .D(pin[1]), .CLK(clk), .CLKB(~clk), .CLKDIV(clkdiv),
    .CE1(1'b1), .CE2(1'b1), .RST(rst), .BITSLIP(slip));
endmodule

// Differential pads, and registers behind an input delay line whose tap is loaded.
module diffio(input clk, input p, n, input d, input late, input [4:0] tap, input ld, output op, on, output reg q = 0, output reg l = 0,
              output [4:0] count, output ready);
  wire i, dl;
  IBUFDS #(.IOSTANDARD("LVDS_25")) a(.O(i), .I(p), .IB(n));
  OBUFDS #(.IOSTANDARD("LVDS_25")) b(.I(d ^ q), .O(op), .OB(on));
  IDELAYCTRL control(.REFCLK(clk), .RST(1'b0), .RDY(ready));
  IDELAYE2 #(.IDELAY_TYPE("VAR_LOAD"), .IDELAY_VALUE(0), .DELAY_SRC("IDATAIN")) line(.DATAOUT(dl), .IDATAIN(late), .C(clk), .CE(1'b0), .INC(1'b0),
    .LD(ld), .CNTVALUEIN(tap), .CNTVALUEOUT(count), .CINVCTRL(1'b0), .DATAIN(1'b0), .LDPIPEEN(1'b0), .REGRST(1'b0));
  always @(posedge clk) begin q <= i; l <= dl; end
endmodule

// The end-of-startup flag, and the clock of the configuration flash made by the design.
module startup(input clk, input [3:0] d, output reg [3:0] q = 0);
  wire done; STARTUPE2 s(.USRCCLKO(q[0]), .USRCCLKTS(1'b0), .EOS(done));
  always @(posedge clk) if (done) q <= q + d;
endmodule

// An MMCM with fractional multiplier and divider: 100 MHz x 9.125 / 36.5 = 25 MHz. Not a case: the reader
// states the ratio and refuses fractions where it has to make the clock itself.
module fraction(input clk, input rst, output reg [3:0] q = 0, output locked);
  wire c, f, g;
  MMCME2_ADV #(.CLKFBOUT_MULT_F(9.125), .CLKOUT0_DIVIDE_F(36.5), .DIVCLK_DIVIDE(1), .CLKIN1_PERIOD(10.0)) m(
    .CLKIN1(clk), .CLKIN2(1'b0), .CLKINSEL(1'b1), .CLKFBIN(f), .CLKFBOUT(f), .CLKOUT0(c), .RST(rst), .PWRDWN(1'b0),
    .LOCKED(locked), .DADDR(7'd0), .DCLK(1'b0), .DEN(1'b0), .DI(16'd0), .DWE(1'b0), .PSCLK(1'b0), .PSEN(1'b0), .PSINCDEC(1'b0));
  BUFG b(.I(c), .O(g));
  always @(posedge g) q <= q + 1;
endmodule
