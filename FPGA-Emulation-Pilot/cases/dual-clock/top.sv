module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    reg [7:0] count_a = 0;
    reg [7:0] sampled_by_b = 0;
    always @(posedge clk_a) if (pins_in[0]) count_a <= count_a + 8'd1;
    always @(posedge clk_b) sampled_by_b <= count_a;
    assign pins_out = {16'd0, sampled_by_b, count_a};
    assign pins_oe = {16'd0, 8'hff, {8{pins_in[1]}}};
endmodule
