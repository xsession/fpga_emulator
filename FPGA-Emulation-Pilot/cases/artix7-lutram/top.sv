// Input lanes: a at 0, b at 8, din at 14, we at 18, ce at 19.
// Output lanes: o1 at 0, o2 at 4, o3 at 8, o4 at 12, o5 at 16.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [17:0] value, enable;
    xc7_design fabric(.clk(clk_a),
        .\a[0] (pins_in[0]),
        .\a[1] (pins_in[1]),
        .\a[2] (pins_in[2]),
        .\a[3] (pins_in[3]),
        .\a[4] (pins_in[4]),
        .\a[5] (pins_in[5]),
        .\a[6] (pins_in[6]),
        .\a[7] (pins_in[7]),
        .\b[0] (pins_in[8]),
        .\b[1] (pins_in[9]),
        .\b[2] (pins_in[10]),
        .\b[3] (pins_in[11]),
        .\b[4] (pins_in[12]),
        .\b[5] (pins_in[13]),
        .\din[0] (pins_in[14]),
        .\din[1] (pins_in[15]),
        .\din[2] (pins_in[16]),
        .\din[3] (pins_in[17]),
        .we(pins_in[18]),
        .ce(pins_in[19]),
        .\o1[0] (value[0]),
        .\o1[1] (value[1]),
        .\o1[2] (value[2]),
        .\o1[3] (value[3]),
        .\o2[0] (value[4]),
        .\o2[1] (value[5]),
        .\o2[2] (value[6]),
        .\o2[3] (value[7]),
        .\o3[0] (value[8]),
        .\o3[1] (value[9]),
        .\o3[2] (value[10]),
        .\o3[3] (value[11]),
        .\o4[0] (value[12]),
        .\o4[1] (value[13]),
        .\o4[2] (value[14]),
        .\o4[3] (value[15]),
        .\o5[0] (value[16]),
        .\o5[1] (value[17]));
    assign enable[17:0] = {18{1'b1}};
    assign pins_out = {14'd0, value};
    assign pins_oe = {14'd0, enable};
endmodule
