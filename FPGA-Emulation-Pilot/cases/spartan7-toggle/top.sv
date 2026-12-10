// Spartan-7 pin wrapper. Input lanes 0 to 3 are a, b, en and rst on balls J15, K14, J14 and J13;
// the clock enters on ball H16. Output lane 0 is y on ball K18, lane 1 is q on ball K17.
module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire y, q;
    xc7_design fabric(.clk(clk_a), .a(pins_in[0]), .b(pins_in[1]), .en(pins_in[2]), .rst(pins_in[3]),
                      .y(y), .q(q));
    assign pins_out = {30'd0, q, y};
    assign pins_oe = 32'h3;
endmodule
