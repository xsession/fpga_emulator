// Input lane 0 is rst_n, lanes 1 and 2 are sel. Output lanes 0 to 4 are led and lane 5 is parity.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [4:0] led;
    wire parity;
    family_probe fabric(.clk(clk_a), .rst_n(pins_in[0]), .sel(pins_in[2:1]), .led(led), .parity(parity));
    assign pins_out = {26'd0, parity, led};
    assign pins_oe = 32'h3f;
endmodule
