// Block-RAM probe shared by the family importers: 256 words of four bits with
// initial contents (7 * address) mod 16, a synchronous write and a registered read
// that returns the old word on a simultaneous write to the same address.
module family_ram(input clk, input [7:0] addr, input we, input [3:0] din, output reg [3:0] dout);
  reg [3:0] mem [0:255];
  integer i;
  initial for (i = 0; i < 256; i = i + 1) mem[i] = i * 7;
  always @(posedge clk) begin
    if (we) mem[addr] <= din;
    dout <= mem[addr];
  end
endmodule
