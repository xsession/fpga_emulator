// Input lanes: d at 0, ce at 2, rst at 3, pin at 4.
// Output lanes: q at 0, cap at 2, rq at 6.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [6:0] value, enable;
    xc7_design fabric(.clk(clk_a),
        .\d[0] (pins_in[0]),
        .\d[1] (pins_in[1]),
        .ce(pins_in[2]),
        .rst(pins_in[3]),
        .\pin[0] (pins_in[4]),
        .\pin[1] (pins_in[5]),
        .\q[0] (value[0]),
        .\q[1] (value[1]),
        .\cap[0] (value[2]),
        .\cap[1] (value[3]),
        .\cap[2] (value[4]),
        .\cap[3] (value[5]),
        .rq(value[6]));
    assign enable[6:0] = {7{1'b1}};
    assign pins_out = {25'd0, value};
    assign pins_oe = {25'd0, enable};
endmodule
