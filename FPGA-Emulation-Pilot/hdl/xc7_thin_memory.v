// Block RAM one bit wide over both halves (32K x 1), and a wide bank of them (32K x 8).
module thin(input clk, input [14:0] a, input [5:0] turn, input [1:0] d, input we, output q, output [7:0] q2);
  wire [14:0] b = {a[14:6], a[5:0] ^ turn};
  (* ram_style="block" *) reg m [0:32767]; reg r = 0; integer i, j;
  initial for (j = 0; j < 32; j = j + 1) for (i = 0; i < 1024; i = i + 1) m[j * 1024 + i] = ^(i * 7'h35) ^ ^j;
  always @(posedge clk) begin if (we) m[a] <= d[0]; r <= m[b]; end
  assign q = r;
  (* ram_style="block" *) reg [7:0] k [0:32767]; reg [7:0] s = 0;
  initial for (j = 0; j < 32; j = j + 1) for (i = 0; i < 1024; i = i + 1) k[j * 1024 + i] = i ^ (i >> 7) ^ (j * 9);
  always @(posedge clk) begin if (we) k[a] <= {4{d}} ^ a[7:0]; s <= k[b]; end
  assign q2 = s;
endmodule
