// Input lanes: rst at 0, d at 1.
// Output lanes: c0 at 0, c1 at 4, c2 at 8, locked at 12.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [12:0] value, enable;
    xc7_design fabric(.clk(clk_a),
        .rst(pins_in[0]),
        .\d[0] (pins_in[1]),
        .\d[1] (pins_in[2]),
        .\c0[0] (value[0]),
        .\c0[1] (value[1]),
        .\c0[2] (value[2]),
        .\c0[3] (value[3]),
        .\c1[0] (value[4]),
        .\c1[1] (value[5]),
        .\c1[2] (value[6]),
        .\c1[3] (value[7]),
        .\c2[0] (value[8]),
        .\c2[1] (value[9]),
        .\c2[2] (value[10]),
        .\c2[3] (value[11]),
        .locked(value[12]));
    assign enable[12:0] = {13{1'b1}};
    assign pins_out = {19'd0, value};
    assign pins_oe = {19'd0, enable};
endmodule
