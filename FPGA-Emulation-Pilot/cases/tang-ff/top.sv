module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire pad_value, pad_known, q, q_known;
    gw_ff reg_cell(.clk(pins_in[0]), .data(pins_in[1]), .control(pins_in[2]), .ce(pins_in[3]),
                   .drive_data(pins_in[4]), .pad_value(pad_value), .pad_known(pad_known), .q(q), .q_known(q_known));
    // Bit 4 reports the continuously enabled Q output buffer. The monitor
    // mask distinguishes an electrically driven, unknown Q from a known value.
    assign pins_out = {27'd0, 1'b1, q_known, pad_known, pad_value, q};
    assign pins_oe = {27'd0, 3'b111, pad_known, q_known};
endmodule
