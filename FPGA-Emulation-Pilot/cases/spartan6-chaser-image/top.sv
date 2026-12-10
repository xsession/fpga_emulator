// Papilio Pro pin wrapper for the netlist read from the image. Input lane 0 is RESET_ on P114,
// output lanes 0 to 7 are the LEDs on P123 to P134. The clock enters on P94.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [7:0] led;
    s6_design fabric(.CLK(clk_a), .RESET_(pins_in[0]), .\LED<0> (led[0]), .\LED<1> (led[1]), .\LED<2> (led[2]),
                     .\LED<3> (led[3]), .\LED<4> (led[4]), .\LED<5> (led[5]), .\LED<6> (led[6]), .\LED<7> (led[7]));
    assign pins_out = {24'd0, led};
    assign pins_oe = 32'hff;
endmodule
