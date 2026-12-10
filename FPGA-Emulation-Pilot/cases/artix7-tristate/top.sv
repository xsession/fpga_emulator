// Input lanes: d at 0, oe at 4, io at 6.
// Output lanes: io at 0, back at 4, t_only at 8.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [8:0] value, enable;
    xc7_design fabric(.clk(clk_a),
        .\d[0] (pins_in[0]),
        .\d[1] (pins_in[1]),
        .\d[2] (pins_in[2]),
        .\d[3] (pins_in[3]),
        .\oe[0] (pins_in[4]),
        .\oe[1] (pins_in[5]),
        .\io[0] ((enable[0] ? value[0] : pins_in[6])),
        .\io[0]__out (value[0]),
        .\io[0]__oe (enable[0]),
        .\io[1] ((enable[1] ? value[1] : pins_in[7])),
        .\io[1]__out (value[1]),
        .\io[1]__oe (enable[1]),
        .\io[2] ((enable[2] ? value[2] : pins_in[8])),
        .\io[2]__out (value[2]),
        .\io[2]__oe (enable[2]),
        .\io[3] ((enable[3] ? value[3] : pins_in[9])),
        .\io[3]__out (value[3]),
        .\io[3]__oe (enable[3]),
        .\back[0] (value[4]),
        .\back[1] (value[5]),
        .\back[2] (value[6]),
        .\back[3] (value[7]),
        .t_only(value[8]),
        .t_only__oe(enable[8]));
    assign enable[7:4] = {4{1'b1}};
    assign pins_out = {23'd0, value};
    assign pins_oe = {23'd0, enable};
endmodule
