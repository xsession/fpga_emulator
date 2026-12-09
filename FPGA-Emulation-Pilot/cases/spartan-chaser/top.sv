module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [7:0] led;
    s6_design fabric(.clk(clk_a), .reset_n(pins_in[0]), .led(led));
    assign pins_out = {24'd0, led};
    assign pins_oe = 32'hff;
endmodule
