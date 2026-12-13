// Input lanes: clkdiv at 0, rst at 1, d at 2, pin at 10, slip at 12.
// Output lanes: q at 0, r at 2.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [13:0] value, enable;
    xc7_design fabric(.clk(clk_a),
        .clkdiv(pins_in[0]),
        .rst(pins_in[1]),
        .\d[0] (pins_in[2]),
        .\d[1] (pins_in[3]),
        .\d[2] (pins_in[4]),
        .\d[3] (pins_in[5]),
        .\d[4] (pins_in[6]),
        .\d[5] (pins_in[7]),
        .\d[6] (pins_in[8]),
        .\d[7] (pins_in[9]),
        .\pin[0] (pins_in[10]),
        .\pin[1] (pins_in[11]),
        .slip(pins_in[12]),
        .\q[0] (value[0]),
        .\q[1] (value[1]),
        .\r[0] (value[2]),
        .\r[1] (value[3]),
        .\r[2] (value[4]),
        .\r[3] (value[5]),
        .\r[4] (value[6]),
        .\r[5] (value[7]),
        .\r[6] (value[8]),
        .\r[7] (value[9]),
        .\r[8] (value[10]),
        .\r[9] (value[11]),
        .\r[10] (value[12]),
        .\r[11] (value[13]));
    assign enable[13:0] = {14{1'b1}};
    assign pins_out = {18'd0, value};
    assign pins_oe = {18'd0, enable};
endmodule
