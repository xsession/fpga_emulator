// 8N1 with a divider rounded to the closest 27 MHz clock period.
module board_uart #(
    parameter integer DIVIDER = 234
) (
    input logic clk, reset, rx,
    input logic [7:0] tx_data,
    input logic tx_start,
    output logic tx = 1, tx_busy = 0,
    output logic [7:0] rx_data = 0,
    output logic rx_valid = 0
);
    localparam WIDTH = $clog2(DIVIDER);
    logic [WIDTH-1:0] tx_timer = 0, rx_timer = 0;
    logic [3:0] tx_bits = 0, rx_bit_index = 0;
    logic [8:0] tx_shift = '1;
    logic [7:0] rx_shift = 0;
    logic rx_sync = 1, rx_meta = 1, rx_active = 0;

    always_ff @(posedge clk) begin
        rx_meta <= rx;
        rx_sync <= rx_meta;
        rx_valid <= 0;
        if (reset) begin
            tx <= 1;
            tx_busy <= 0;
            rx_active <= 0;
        end else begin
            if (tx_start && !tx_busy) begin
                tx <= 0;
                tx_shift <= {1'b1, tx_data};
                tx_bits <= 9;
                tx_timer <= WIDTH'(DIVIDER - 1);
                tx_busy <= 1;
            end else if (tx_busy) begin
                if (tx_timer != 0) tx_timer <= tx_timer - 1'b1;
                else if (tx_bits == 0) tx_busy <= 0;
                else begin
                    tx <= tx_shift[0];
                    tx_shift <= {1'b1, tx_shift[8:1]};
                    tx_bits <= tx_bits - 1'b1;
                    tx_timer <= WIDTH'(DIVIDER - 1);
                end
            end

            if (!rx_active && !rx_sync) begin
                rx_active <= 1;
                rx_timer <= WIDTH'(DIVIDER / 2 - 1);
                rx_bit_index <= 0;
            end else if (rx_active) begin
                if (rx_timer != 0) rx_timer <= rx_timer - 1'b1;
                else begin
                    rx_timer <= WIDTH'(DIVIDER - 1);
                    rx_bit_index <= rx_bit_index + 1'b1;
                    if (rx_bit_index == 0) rx_active <= !rx_sync;
                    else if (rx_bit_index <= 8) rx_shift <= {rx_sync, rx_shift[7:1]};
                    else begin
                        rx_active <= 0;
                        if (rx_sync) begin
                            rx_data <= rx_shift;
                            rx_valid <= 1;
                        end
                    end
                end
            end
        end
    end
endmodule
