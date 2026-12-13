// Input lanes: g at 0, d at 1, ge at 5, clr at 6.
// Output lanes: q at 0, r at 4.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [4:0] value, enable;
    xc7_design fabric(.clk(clk_a),
        .g(pins_in[0]),
        .\d[0] (pins_in[1]),
        .\d[1] (pins_in[2]),
        .\d[2] (pins_in[3]),
        .\d[3] (pins_in[4]),
        .ge(pins_in[5]),
        .clr(pins_in[6]),
        .\q[0] (value[0]),
        .\q[1] (value[1]),
        .\q[2] (value[2]),
        .\q[3] (value[3]),
        .r(value[4]));
    assign enable[4:0] = {5{1'b1}};
    assign pins_out = {27'd0, value};
    assign pins_oe = {27'd0, enable};
endmodule
