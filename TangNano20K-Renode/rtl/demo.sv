module tangnano20k_design (
    input logic sim_reset,
    input logic [88:1] pads,
    output logic [88:1] drive,
    output logic [88:1] enable
);
    wire clk = pads[4];
    logic [31:0] flash_word = 0;
    logic [23:0] spi_divider = 0;
    logic [6:0] spi_bit = 0;
    logic sclk = 0, flash_done = 0, flash_selected = 0;
    localparam logic [31:0] READ_COMMAND = 32'h03000000;

    logic [31:0] count = 0;
    logic [7:0] rx_data, tx_data;
    logic rx_valid, tx_busy;
    logic tx_start = 0, tx_line;
    logic [7:0] pending_byte;
    logic pending = 0;

    board_uart uart (
        .clk(clk), .reset(sim_reset), .rx(pads[70]), .tx_data(tx_data),
        .tx_start(tx_start), .tx(tx_line), .tx_busy(tx_busy),
        .rx_data(rx_data), .rx_valid(rx_valid)
    );

    always_comb begin
        drive = '0;
        enable = '0;
        drive[20:15] = ~{pads[42], flash_done, count[10], flash_word == 32'h54414e47,
                         pads[87], pads[88]};
        enable[20:15] = '1;
        drive[48] = pads[42]; // External GPIO example, with readback via the LCD DE pad.
        enable[48] = 1;
        drive[59] = sclk;
        drive[60] = !flash_selected;
        drive[61] = spi_bit < 32 ? READ_COMMAND[31 - spi_bit[4:0]] : 1'b0;
        enable[61:59] = '1;
        drive[69] = tx_line;
        enable[69] = 1;
    end

    always_ff @(posedge clk) begin
        tx_start <= 0;
        if (sim_reset) begin
            count <= 0;
            pending <= 0;
            spi_divider <= 0;
            spi_bit <= 0;
            flash_word <= 0;
            sclk <= 0;
            flash_done <= 0;
            flash_selected <= 0;
        end else begin
            count <= count + 1'b1;
            if (pending && !tx_busy && !tx_start) begin
                tx_data <= pending_byte;
                tx_start <= 1;
                pending <= 0;
            end
            if (rx_valid) begin
                pending_byte <= rx_data;
                pending <= 1;
            end
            if (!flash_done) begin
                flash_selected <= 1;
                spi_divider <= spi_divider + 1'b1;
                if (spi_divider == 3) begin
                    spi_divider <= 0;
                    if (!sclk) begin
                        sclk <= 1;
                        if (spi_bit >= 32) flash_word <= {flash_word[30:0], pads[62]};
                    end else begin
                        sclk <= 0;
                        if (spi_bit == 63) begin
                            flash_done <= 1;
                            flash_selected <= 0;
                        end else spi_bit <= spi_bit + 1'b1;
                    end
                end
            end
        end
    end
endmodule
