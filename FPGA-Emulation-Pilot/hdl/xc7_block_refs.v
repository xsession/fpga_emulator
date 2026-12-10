// References for the designs in xc7_block_designs.v where the design itself is a vendor
// primitive. The block RAM reference is the reader's own model with the primitive's
// settings written out, so it checks the decoding of the image, not the model.

module prim_gold(input clk, input [6:0] aa, input [7:0] ab, input [7:0] din, input [1:0] wea, input web, input ena, enb, rsta, rstb, regce, rstreg,
            output [17:0] qa, output [8:0] qb);
  wire [15:0] doa, dob; wire [1:0] dopa, dopb;
  xc7_ramb18 #(.READ_WIDTH_A(18), .WRITE_WIDTH_A(18), .WRITE_MODE_A(0), .DOA_REG(1), .READ_WIDTH_B(9), .WRITE_WIDTH_B(9), .WRITE_MODE_B(2),
             .INIT_A(18'h12345), .SRVAL_A(18'h2abcd), .INIT_B(18'h10055), .SRVAL_B(18'h000aa),
             .INIT({256'hdeadbeefcafef00d_0123456789abcdef_5555aaaa3333cccc_0ff0f00f12345678, 1536'd0, 256'h0123456789abcdef_fedcba9876543210_0f1e2d3c4b5a6978_8796a5b4c3d2e1f0}),
             .INITP({1792'd0, 256'h00ff00ff00ff00ff_0f0f0f0f0f0f0f0f_3333333333333333_5555555555555555}))
    ram (.clka(clk), .clkb(clk), .ena(ena), .enb(enb), .regcea(regce), .regceb(1'b1), .rstrama(rsta), .rstramb(rstb), .rstrega(rstreg), .rstregb(1'b0),
         .addra({3'b000, aa, 4'b1111}), .addrb({3'b000, ab, 3'b111}), .dia({din, ~din}), .dib({8'h00, din ^ 8'h3c}), .dipa({din[0], din[7]}), .dipb({1'b0, din[4]}),
         .wea(wea), .webwe({2'b00, web, web}), .doa(doa), .dob(dob), .dopa(dopa), .dopb(dopb));
  assign qa = {dopa, doa};
  assign qb = {dopb[0], dob[7:0]};
endmodule

// Edge behaviour as the 7-series SelectIO guide describes it.
module ODDR #(parameter DDR_CLK_EDGE="OPPOSITE_EDGE", parameter INIT=1'b0, parameter SRTYPE="SYNC") (output Q, input C, CE, D1, D2, R, S);
  reg r = INIT, f = INIT, h = INIT;
  always @(posedge C) if (CE) begin r <= D1; h <= D2; end
  always @(negedge C) if (CE) f <= (DDR_CLK_EDGE == "SAME_EDGE") ? h : D2;
  assign Q = C ? r : f;
endmodule
module IDDR #(parameter DDR_CLK_EDGE="OPPOSITE_EDGE", parameter INIT_Q1=1'b0, parameter INIT_Q2=1'b0, parameter SRTYPE="SYNC") (output Q1, Q2, input C, CE, D, R, S);
  reg p = INIT_Q1, n = INIT_Q2, p2 = INIT_Q1, n2 = INIT_Q2;
  always @(posedge C) if (CE) begin p <= D; p2 <= p; n2 <= n; end
  always @(negedge C) if (CE) n <= D;
  assign Q1 = (DDR_CLK_EDGE == "SAME_EDGE_PIPELINED") ? p2 : p;
  assign Q2 = (DDR_CLK_EDGE == "OPPOSITE_EDGE") ? n : n2;
endmodule

// Clocks of the pllsync design as the reader writes them without simulated time: lock on
// the eighth input edge, every output rising on that edge.
module pllsync_ref(input clk, input rst, input [1:0] d, output [3:0] c0, output [3:0] c1, output [3:0] c2, output reg locked);
  reg [3:0] seen = 0; reg [4:0] phase = 0;
  reg g1 = 0, g2 = 0;
  initial locked = 0;
  always @(posedge clk or posedge rst)
    if (rst) begin seen <= 0; locked <= 0; phase <= 0; g1 <= 0; g2 <= 0; end
    else if (!locked) begin seen <= seen + 1; if (seen == 7) begin locked <= 1; g1 <= 1; g2 <= 1; phase <= 1; end end
    else begin phase <= phase + 1; g1 <= ~phase[0]; g2 <= ~phase[1]; end
  wire g0 = locked & clk;
  reg [3:0] r0 = 0, r1 = 0, r2 = 0;
  always @(posedge g0) r0 <= r0 + {2'b0, d} + 1;
  always @(posedge g1) r1 <= r1 + {2'b0, d} + 1;
  always @(posedge g2) r2 <= r2 + {2'b0, d} + 1;
  assign c0 = r0, c1 = r1, c2 = r2;
endmodule

// The tri_pads design with each pad split into the level seen, the level driven and the
// drive enable.
module tri_pads_ref(input clk, input [3:0] d, input [1:0] oe, input [3:0] io_in, output [3:0] io_out, io_oe,
                    output [3:0] back, output t_only, t_only_oe);
  reg [3:0] r = 0;
  always @(posedge clk) r <= d;
  assign io_out = {r[3:2], d[1:0]};
  assign io_oe = {oe[1], oe[1], oe[0], oe[0]};
  assign back = io_in ^ {4{oe[0]}};
  assign t_only = d[0];
  assign t_only_oe = ~oe[1];
endmodule
