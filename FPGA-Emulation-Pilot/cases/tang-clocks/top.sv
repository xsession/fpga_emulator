// Input lane 0 is the UART receive pad. Output lane 0 is the transmit pad, lanes 1 to 4 are the LEDs
// as the design drives them.
// Clock B is the PLL output: the case states its frequency and the importer checks the ratio.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire tx;
    wire [3:0] led;
    gowin_design fabric(.clk(clk_a), .pll_clkout(clk_b), .rx(pins_in[0]), .tx(tx), .\led[0] (led[0]), .\led[1] (led[1]), .\led[2] (led[2]), .\led[3] (led[3]));
    assign pins_out = {27'd0, led, tx};
    assign pins_oe = 32'h1f;
endmodule
