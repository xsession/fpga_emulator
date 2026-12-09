module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    // Fixture time is independent of the DUT state. An early or late
    // capture therefore samples a different pad value.
    logic [2:0] phase = 0;
    logic [13:0] slot = 0;
    always @(posedge clk_a) begin
        if (phase == 4) begin
            phase <= 0;
            slot <= slot + 1'b1;
        end else phase <= phase + 1'b1;
    end
    wire [13:0] following = slot + 1'b1;
    wire upcoming_write = following[1:0] == 1;
    wire upcoming_idle = following[1:0] == 3;
    wire compare0 = upcoming_write ? following[2] : (!upcoming_idle || following[3:2] == 1);
    wire compare1 = upcoming_write ? following[3] : (!upcoming_idle || following[3:2] == 2);

    wire ram_drive = !slot[0] && phase < 3;
    wire fpga_drive = slot[1:0] == 1 && phase >= 1 && phase <= 3;
    wire [7:0] sequence_byte = slot[9:2] ^ (slot[1] ? 8'h69 : 8'h96);
    wire [7:0] ram_data = sequence_byte ^ (phase == 2 ? 8'h00 : 8'h5a);
    wire [7:0] dio, known, overlap, conflict;
    bidirectional_bus pads(.a_out(8'hb4), .a_enable({8{fpga_drive}}), .a_known(8'hff),
        .b_out(ram_data), .b_enable({8{ram_drive}}), .b_known(8'hff),
        .value(dio), .known(known), .overlap(overlap), .conflict(conflict));

    wire [7:0] address;
    wire [3:0] state_bits, next_state_bits;
    wire capture_enable;
    s6_capture capture(.clk(clk_a), .dio(dio), .write_mode(upcoming_write),
        .compare0(compare0), .compare1(compare1), .address(address),
        .state_bits(state_bits), .capture_enable(capture_enable), .next_state_bits(next_state_bits));
    wire [3:0] bank = slot[13:10];
    wire [11:0] rgb;
    s6_design palettes(.clk(clk_a), .address(address), .palette(bank < 13 ? bank : 4'd0), .rgb(rgb));
    assign pins_out = {next_state_bits, state_bits, capture_enable, &known,
                       |overlap, |conflict, address, rgb};
    assign pins_oe = 32'hffffffff;
endmodule
