// Input lanes: clk2 at 0, s at 1, ce at 2, d at 3.
// Output lanes: q0 at 0, q1 at 4, q2 at 8.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [11:0] value, enable;
    xc7_design fabric(.clk(clk_a),
        .clk2(pins_in[0]),
        .s(pins_in[1]),
        .ce(pins_in[2]),
        .\d[0] (pins_in[3]),
        .\d[1] (pins_in[4]),
        .\d[2] (pins_in[5]),
        .\d[3] (pins_in[6]),
        .\q0[0] (value[0]),
        .\q0[1] (value[1]),
        .\q0[2] (value[2]),
        .\q0[3] (value[3]),
        .\q1[0] (value[4]),
        .\q1[1] (value[5]),
        .\q1[2] (value[6]),
        .\q1[3] (value[7]),
        .\q2[0] (value[8]),
        .\q2[1] (value[9]),
        .\q2[2] (value[10]),
        .\q2[3] (value[11]));
    assign enable[11:0] = {12{1'b1}};
    assign pins_out = {20'd0, value};
    assign pins_oe = {20'd0, enable};
endmodule
