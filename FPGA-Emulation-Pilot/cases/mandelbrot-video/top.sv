module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output logic [31:0] pins_out, pins_oe);
    wire [1:0] command = pins_in[29:28];
    logic [7:0] palette = 0;
    logic [10:0] cursor_x = 2047;
    logic [9:0] cursor_y = 1023;
    // The upstream controller's WE/OE/tri registers have no VHDL initial
    // value. Its pads acquire a defined control word at the first clock.
    logic controls_valid = 0;
    always @(posedge clk_a) begin
        controls_valid <= 1;
        if (command == 2) palette <= pins_in[7:0];
        if (command == 3) begin
            cursor_x <= pins_in[10:0];
            cursor_y <= pins_in[20:11];
        end
    end

    wire [18:0] address;
    wire [7:0] fpga_data, ram_data, ram_oe, ram_known;
    wire [7:0] dio, dio_known, overlap, conflict, palette_address;
    wire [11:0] palette_rgb, rgb;
    wire fpga_drive, ce_n, oe_n, we_n, hsync, vsync, fifo_read;
    wire [3:0] physical_state, physical_next;
    wire write_pending, h_visible, v_visible, capture_enable;
    s6_capture capture(.clk(clk_a), .dio(dio), .write_mode(write_pending),
        .compare0(h_visible), .compare1(v_visible), .address(palette_address),
        .state_bits(physical_state), .capture_enable(capture_enable),
        .next_state_bits(physical_next));
    VgaSram controller(.clk_200(clk_a), .fifo_empty(command != 1),
        .fifo_x_out(pins_in[27:18]), .fifo_y_out(pins_in[17:8]),
        .fifo_data_out(pins_in[7:0]), .fifo_rd_en(fifo_read),
        .cursorX(cursor_x), .cursorY(cursor_y), .current_colormap(palette),
        .ad(address), .dio_out(fpga_data), .dio_drive(fpga_drive),
        .physical_state(physical_state), .physical_next(physical_next),
        .write_pending(write_pending), .h_visible(h_visible), .v_visible(v_visible),
        .palette_rgb(palette_rgb),
        .we_n(we_n), .oe_n(oe_n), .ce_n(ce_n),
        .vga_hsync(hsync), .vga_vsync(vsync),
        .vga_red(rgb[11:8]), .vga_green(rgb[7:4]), .vga_blue(rgb[3:0]));
    s6_design palettes(.clk(clk_a), .address(palette_address),
        .palette(palette <= 12 ? palette[3:0] : 4'd0), .rgb(palette_rgb));
    async_sram #(.FILL_KNOWN(1), .INIT_FILE("frame.hex")) ram(
        .address(address), .ce_n(ce_n | !controls_valid), .we_n(we_n), .oe_n(oe_n),
        .bus_value(dio), .bus_known(dio_known), .data_out(ram_data),
        .data_enable(ram_oe), .data_known(ram_known));
    bidirectional_bus pads(.a_out(fpga_data), .a_enable({8{controls_valid && fpga_drive}}),
        .a_known(8'hff), .b_out(ram_data), .b_enable(ram_oe), .b_known(ram_known),
        .value(dio), .known(dio_known), .overlap(overlap), .conflict(conflict));

    // The test connector exposes the actual VGA signals in view 0. Views 1
    // and 2 allow bus transactions and the registered address to be checked.
    always_comb begin
        case (pins_in[31:30])
            1: begin
                pins_out = {(|ram_oe), fpga_drive, ce_n, oe_n, we_n, dio, address};
                pins_oe = {5'h1f, dio_known, 19'h7ffff};
            end
            2: begin
                pins_out = {5'd0, fifo_read, (|overlap), (|conflict), dio_known,
                            palette, palette_address};
                pins_oe = 32'h07ffffff;
            end
            default: begin
                pins_out = {18'd0, vsync, hsync, rgb};
                pins_oe = 32'h00003fff;
            end
        endcase
    end
endmodule
