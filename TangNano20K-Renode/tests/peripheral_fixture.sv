// A replacement design used to exercise the display connector, WS2812, and SDRAM.
module tangnano20k_design (
    input logic sim_reset,
    input logic [88:1] pads,
    output logic [88:1] drive,
    output logic [88:1] enable
);
    wire clk = pads[4];
    logic [17:0] cycle = 0;
    always_ff @(posedge clk) begin
        if (sim_reset) cycle <= 0;
        else cycle <= cycle + 1'b1;
    end

    wire [3:0] pixel_slot = cycle[4:1];
    wire [15:0] color = (pixel_slot == 2 || pixel_slot == 6) ? 16'hf800 :
                       (pixel_slot == 3 || pixel_slot == 7) ? 16'h07e0 : 0;
    // WS2812 sends its 24-bit word in GRB order, MSB first, with a low latch gap.
    localparam logic [23:0] GRB = 24'h341256;
    wire [17:0] led_cell = cycle / 34;
    wire [17:0] led_phase = cycle % 34;
    wire pixel_valid = (pixel_slot == 2 || pixel_slot == 3 || pixel_slot == 6 || pixel_slot == 7);
    wire [5:0] audio_cell = cycle[6:1];
    wire audio_ws = audio_cell < 16 || audio_cell >= 33;
    localparam logic [15:0] AUDIO_LEFT = 16'h1456, AUDIO_RIGHT = 16'h89ab;
    logic [2:0] sdr_command;
    logic [10:0] sdr_addr;
    logic [31:0] write_data, read_data;
    logic [3:0] write_mask, read_valid;
    logic sdr_error;
    logic sdr_pass = 0, sd_pass = 0;
    logic [7:0] sd_reply = 0;
    localparam logic [47:0] SD_GO_IDLE = 48'h400000000095;
    wire sd_selected = cycle >= 640 && cycle < 1152;
    wire [5:0] sd_bit = cycle[8:3] - 6'd16;
    always_ff @(posedge clk) begin
        if (sim_reset) begin
            sd_reply <= 0;
            sd_pass <= 0;
        end else if (sd_selected && cycle[2:0] == 3'd4 && sd_bit >= 56) begin
            sd_reply <= {sd_reply[6:0], pads[84]};
            if (sd_bit == 63) sd_pass <= {sd_reply[6:0], pads[84]} == 1;
        end
    end

    tangnano20k_sdram32 memory (
        .clk(clk), .reset(sim_reset), .cke(1'b1), .cs_n(1'b0),
        .ras_n(sdr_command[2]), .cas_n(sdr_command[1]), .we_n(sdr_command[0]),
        .addr(sdr_addr), .ba(sdr_command == 3'b000 ? 2'd0 : 2'd2), .dqm(write_mask), .dq_from_controller(write_data),
        .dq_to_controller(read_data), .dq_valid(read_valid), .protocol_error(sdr_error)
    );

    always_comb begin
        sdr_command = 3'b111;
        sdr_addr = 0;
        write_data = 0;
        write_mask = 0;
        case (cycle)
            3: begin
                sdr_command = 3'b000;
                sdr_addr = 11'h020;
            end
            7: begin
                sdr_command = 3'b011;
                sdr_addr = 11'h312;
            end
            10: begin
                sdr_command = 3'b100;
                sdr_addr = 11'h017;
                write_data = 32'h12345678;
            end
            11: begin
                sdr_command = 3'b100;
                sdr_addr = 11'h017;
                write_data = 32'hbbccaaee;
                write_mask = 4'b1101;
            end
            14: begin
                sdr_command = 3'b101;
                sdr_addr = 11'h417;
            end
            default: begin end
        endcase
    end

    always_ff @(posedge clk) begin
        if (sim_reset) sdr_pass <= 0;
        else if (cycle == 17) sdr_pass <= !sdr_error && read_valid == 4'hf && read_data == 32'h1234aa78;
    end

    always_comb begin
        drive = '0;
        enable = '0;
        drive[26] = pixel_slot == 0;
        drive[48] = pixel_valid;
        drive[56] = cycle[0];
        drive[55] = audio_ws;
        drive[54] = (audio_cell >= 17 && audio_cell <= 32) ? AUDIO_LEFT[4'(32 - audio_cell)] :
                    (audio_cell >= 34 && audio_cell <= 49) ? AUDIO_RIGHT[4'(49 - audio_cell)] : 1'b0;
        drive[77] = cycle[0];
        drive[79] = led_cell < 24 && led_phase < (GRB[5'(23 - led_cell)] ? 21 : 9);
        enable[26] = 1;
        enable[48] = 1;
        enable[56:54] = '1;
        enable[77] = 1;
        enable[79] = 1;
        drive[83] = cycle < 1152 && cycle[2];
        drive[82] = sd_selected && sd_bit < 48 ? SD_GO_IDLE[6'(47 - sd_bit)] : 1'b1;
        drive[81] = !sd_selected;
        enable[83:81] = '1;
        drive[16] = !sd_pass;
        enable[16] = 1;
        drive[15] = !sdr_pass;
        enable[15] = 1;
        for (int bit_idx = 0; bit_idx < 5; bit_idx++) begin
            drive[42 - bit_idx] = color[11 + bit_idx];
            drive[31 - bit_idx] = color[bit_idx];
            enable[42 - bit_idx] = 1;
            enable[31 - bit_idx] = 1;
        end
        for (int bit_idx = 0; bit_idx < 6; bit_idx++) begin
            drive[37 - bit_idx] = color[5 + bit_idx];
            enable[37 - bit_idx] = 1;
        end
    end
endmodule
