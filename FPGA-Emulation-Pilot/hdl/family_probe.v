// Probe design shared by the family importers. One clock, a synchronous
// active-low reset, an 8-bit counter, a rotating five-bit pattern, a four-way
// output multiplexer and a parity tree. It exercises registers with and
// without enable, a carry chain, wide LUTs and a combinational input-to-output path.
module family_probe(input clk, input rst_n, input [1:0] sel, output [4:0] led, output parity);
  reg [7:0] count = 8'd0;
  reg [4:0] chase = 5'b00001;
  always @(posedge clk) begin
    if (!rst_n) begin
      count <= 8'd0;
      chase <= 5'b00001;
    end else begin
      count <= count + 8'd1;
      if (count[1:0] == 2'b11) chase <= {chase[3:0], chase[4]};
    end
  end
  assign led = sel == 2'd0 ? chase : sel == 2'd1 ? count[4:0] : sel == 2'd2 ? count[7:3] : ~chase;
  assign parity = ^count ^ sel[0];
endmodule
