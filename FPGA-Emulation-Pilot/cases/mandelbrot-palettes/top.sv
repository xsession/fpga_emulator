module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [11:0] rgb;
    s6_design palettes(.clk(clk_a), .address(pins_in[7:0]), .palette(pins_in[11:8]), .rgb(rgb));
    assign pins_out = {20'd0, rgb};
    assign pins_oe = 32'hfff;
endmodule
