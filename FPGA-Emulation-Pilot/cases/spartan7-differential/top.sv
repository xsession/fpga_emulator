// Input lanes: p at 0, n at 1, d at 2, late at 3, tap at 4, ld at 9.
// Output lanes: op at 0, on at 1, q at 2, l at 3, count at 4, ready at 9.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [9:0] value, enable;
    xc7_design fabric(.clk(clk_a),
        .p(pins_in[0]),
        .n(pins_in[1]),
        .d(pins_in[2]),
        .late(pins_in[3]),
        .\tap[0] (pins_in[4]),
        .\tap[1] (pins_in[5]),
        .\tap[2] (pins_in[6]),
        .\tap[3] (pins_in[7]),
        .\tap[4] (pins_in[8]),
        .ld(pins_in[9]),
        .op(value[0]),
        .on(value[1]),
        .q(value[2]),
        .l(value[3]),
        .\count[0] (value[4]),
        .\count[1] (value[5]),
        .\count[2] (value[6]),
        .\count[3] (value[7]),
        .\count[4] (value[8]),
        .ready(value[9]));
    assign enable[9:0] = {10{1'b1}};
    assign pins_out = {22'd0, value};
    assign pins_oe = {22'd0, enable};
endmodule
