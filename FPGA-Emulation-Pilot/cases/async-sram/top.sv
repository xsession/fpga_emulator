module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [7:0] value, known, overlap, conflict, ram_out, ram_enable, ram_known;
    async_sram #(.ADDRESS_BITS(5)) ram(
        .address(pins_in[20:16]), .ce_n(pins_in[21]), .oe_n(pins_in[22]), .we_n(pins_in[23]),
        .bus_value(value), .bus_known(known), .data_out(ram_out),
        .data_enable(ram_enable), .data_known(ram_known));
    bidirectional_bus pads(.a_out(pins_in[7:0]), .a_enable(pins_in[15:8]),
        .a_known(8'hff), .b_out(ram_out), .b_enable(ram_enable), .b_known(ram_known),
        .value(value), .known(known), .overlap(overlap), .conflict(conflict));
    assign pins_out = {conflict, overlap, ram_enable, value};
    assign pins_oe = {24'hffffff, known};
endmodule
