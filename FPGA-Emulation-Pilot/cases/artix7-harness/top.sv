// Arty A7 harness wrapper. Input lanes 0 to 7 are din[0..7] (switches and buttons),
// output lanes 0 to 7 are dout[0..7] (LEDs). The clock enters on ball E3.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [7:0] dout;
    xc7_design fabric(.clk(clk_a),
        .\din[0] (pins_in[0]), .\din[1] (pins_in[1]), .\din[2] (pins_in[2]), .\din[3] (pins_in[3]),
        .\din[4] (pins_in[4]), .\din[5] (pins_in[5]), .\din[6] (pins_in[6]), .\din[7] (pins_in[7]),
        .\dout[0] (dout[0]), .\dout[1] (dout[1]), .\dout[2] (dout[2]), .\dout[3] (dout[3]),
        .\dout[4] (dout[4]), .\dout[5] (dout[5]), .\dout[6] (dout[6]), .\dout[7] (dout[7]));
    assign pins_out = {24'd0, dout};
    assign pins_oe = 32'hff;
endmodule
