// Clock A is the board clock; B, C and D are the PLL outputs the image names, clocked by the
// emulator at the frequency, phase and duty cycle the decoded settings give. Lanes 0 to 15 are the LEDs.
module fpga_top(input wire clk_a, clk_b, clk_c, clk_d, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [15:0] led;
    gowin_design fabric(.clk(clk_a), .pll_clkout(clk_b), .pll_clkoutp(clk_c), .pll_clkoutd(clk_d), .\led[0] (led[0]), .\led[1] (led[1]), .\led[2] (led[2]), .\led[3] (led[3]), .\led[4] (led[4]), .\led[5] (led[5]), .\led[6] (led[6]), .\led[7] (led[7]), .\led[8] (led[8]), .\led[9] (led[9]), .\led[10] (led[10]), .\led[11] (led[11]), .\led[12] (led[12]), .\led[13] (led[13]), .\led[14] (led[14]), .\led[15] (led[15]));
    assign pins_out = {16'd0, led};
    assign pins_oe = 32'hffff;
endmodule
