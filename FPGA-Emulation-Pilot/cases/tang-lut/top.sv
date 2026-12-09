module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire pad15;
    gw_lut4 probe(.pads(pins_in[3:0]), .led_n(pad15));
    assign pins_out = {31'd0, pad15};
    assign pins_oe = 32'd1;
endmodule
