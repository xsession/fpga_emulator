// Input lanes: ce at 0, clr at 1, d at 2.
// Output lanes: q at 0.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [3:0] value, enable;
    xc7_design fabric(.clk(clk_a),
        .ce(pins_in[0]),
        .clr(pins_in[1]),
        .\d[0] (pins_in[2]),
        .\d[1] (pins_in[3]),
        .\d[2] (pins_in[4]),
        .\d[3] (pins_in[5]),
        .\q[0] (value[0]),
        .\q[1] (value[1]),
        .\q[2] (value[2]),
        .\q[3] (value[3]));
    assign enable[3:0] = {4{1'b1}};
    assign pins_out = {28'd0, value};
    assign pins_oe = {28'd0, enable};
endmodule
