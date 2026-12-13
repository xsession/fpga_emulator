// Input lanes: a at 0, turn at 15, d at 21, we at 23.
// Output lanes: q at 0, q2 at 1.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [8:0] value, enable;
    xc7_design fabric(.clk(clk_a),
        .\a[0] (pins_in[0]),
        .\a[1] (pins_in[1]),
        .\a[2] (pins_in[2]),
        .\a[3] (pins_in[3]),
        .\a[4] (pins_in[4]),
        .\a[5] (pins_in[5]),
        .\a[6] (pins_in[6]),
        .\a[7] (pins_in[7]),
        .\a[8] (pins_in[8]),
        .\a[9] (pins_in[9]),
        .\a[10] (pins_in[10]),
        .\a[11] (pins_in[11]),
        .\a[12] (pins_in[12]),
        .\a[13] (pins_in[13]),
        .\a[14] (pins_in[14]),
        .\turn[0] (pins_in[15]),
        .\turn[1] (pins_in[16]),
        .\turn[2] (pins_in[17]),
        .\turn[3] (pins_in[18]),
        .\turn[4] (pins_in[19]),
        .\turn[5] (pins_in[20]),
        .\d[0] (pins_in[21]),
        .\d[1] (pins_in[22]),
        .we(pins_in[23]),
        .q(value[0]),
        .\q2[0] (value[1]),
        .\q2[1] (value[2]),
        .\q2[2] (value[3]),
        .\q2[3] (value[4]),
        .\q2[4] (value[5]),
        .\q2[5] (value[6]),
        .\q2[6] (value[7]),
        .\q2[7] (value[8]));
    assign enable[8:0] = {9{1'b1}};
    assign pins_out = {23'd0, value};
    assign pins_oe = {23'd0, enable};
endmodule
