// Artix-7 (Arty A7 pads) pin wrapper. Input lane 0 is rst_n on ball C2, lanes 1 and 2 are sel on A8 and C11. Output lanes 0 to 4
// are the LEDs on H5, J5, T9, T10 and E1, lane 5 is parity on F6. The clock enters on E3.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [4:0] led;
    wire parity;
    xc7_design fabric(.clk(clk_a), .rst_n(pins_in[0]), .\sel[0] (pins_in[1]), .\sel[1] (pins_in[2]),
                      .\led[0] (led[0]), .\led[1] (led[1]), .\led[2] (led[2]), .\led[3] (led[3]),
                      .\led[4] (led[4]), .parity(parity));
    assign pins_out = {26'd0, parity, led};
    assign pins_oe = 32'h3f;
endmodule
