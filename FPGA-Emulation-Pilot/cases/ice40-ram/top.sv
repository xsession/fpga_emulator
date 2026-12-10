// Input lanes 0 to 7 are addr, lane 8 is we, lanes 9 to 12 are din. Output lanes 0 to 3 are dout.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [3:0] dout;
    ice40_design fabric(.clk(clk_a),
        .\addr[0] (pins_in[0]), .\addr[1] (pins_in[1]), .\addr[2] (pins_in[2]), .\addr[3] (pins_in[3]),
        .\addr[4] (pins_in[4]), .\addr[5] (pins_in[5]), .\addr[6] (pins_in[6]), .\addr[7] (pins_in[7]),
        .we(pins_in[8]),
        .\din[0] (pins_in[9]), .\din[1] (pins_in[10]), .\din[2] (pins_in[11]), .\din[3] (pins_in[12]),
        .\dout[0] (dout[0]), .\dout[1] (dout[1]), .\dout[2] (dout[2]), .\dout[3] (dout[3]));
    assign pins_out = {28'd0, dout};
    assign pins_oe = 32'hf;
endmodule
