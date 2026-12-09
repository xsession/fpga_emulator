// Functional 64 Mbit SDR SDRAM used with the package-internal GW2AR controller pins.
// Timing checks such as tRCD, refresh interval, power-up, and bus turnaround are external.
module tangnano20k_sdram32 (
    input logic clk, reset, cke, cs_n, ras_n, cas_n, we_n,
    input logic [10:0] addr,
    input logic [1:0] ba,
    input logic [3:0] dqm,
    input logic [31:0] dq_from_controller,
    output logic [31:0] dq_to_controller = 0,
    output logic [3:0] dq_valid = 0,
    output logic protocol_error = 0
);
    logic [31:0] memory [0:(1<<21)-1];
    logic [3:0] active = 0;
    logic [10:0] rows [4];
    logic [3:0] programmed_burst = 1, remaining = 0;
    logic [2:0] cas_latency = 2, read_delay = 0;
    logic [1:0] bank = 0;
    logic [7:0] start_column = 0;
    logic [3:0] beat = 0, length = 1;
    logic [3:0] read_mask_delay1 = 0, read_mask_delay2 = 0;
    logic single_write = 0, writing = 0, auto_close = 0;
    wire [2:0] command = cs_n ? 3'b111 : {ras_n, cas_n, we_n};

    function automatic logic [7:0] column_for_beat(
        input logic [7:0] first, input logic [3:0] offset, span
    );
        logic [7:0] mask;
        mask = {4'b0, span} - 1'b1;
        return (first & ~mask) | ((first + {4'b0, offset}) & mask);
    endfunction

    task automatic write_word(input logic [20:0] index);
        for (int lane = 0; lane < 4; ++lane)
            if (!dqm[lane]) memory[index][lane*8+:8] <= dq_from_controller[lane*8+:8];
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            active <= 0;
            programmed_burst <= 1;
            single_write <= 0;
            cas_latency <= 2;
            remaining <= 0;
            dq_valid <= 0;
            read_mask_delay1 <= 0;
            read_mask_delay2 <= 0;
            protocol_error <= 0;
        end else if (cke) begin
            dq_valid <= 0;
            read_mask_delay1 <= dqm;
            read_mask_delay2 <= read_mask_delay1;
            if (remaining != 0 && command == 3'b111) begin
                if (read_delay != 0) read_delay <= read_delay - 1'b1;
                else begin
                    if (writing)
                        write_word({bank, rows[bank], column_for_beat(start_column, beat, length)});
                    else begin
                        dq_to_controller <= memory[{bank, rows[bank], column_for_beat(start_column, beat, length)}];
                        dq_valid <= ~read_mask_delay2;
                    end
                    beat <= beat + 1'b1;
                    remaining <= remaining - 1'b1;
                    if (remaining == 1 && auto_close) active[bank] <= 0;
                end
            end
            case (command)
                3'b000: begin // LOAD MODE REGISTER
                    if (active != 0 || remaining != 0 || ba != 0 || addr[10] ||
                        addr[8:7] != 0 || addr[3] || addr[2:0] > 3 ||
                        (addr[6:4] != 2 && addr[6:4] != 3))
                        protocol_error <= 1;
                    else begin
                        programmed_burst <= 4'd1 << addr[2:0];
                        single_write <= addr[9];
                        cas_latency <= addr[6:4];
                    end
                end
                3'b001: begin // AUTO REFRESH
                    if (active != 0 || remaining != 0) protocol_error <= 1;
                end
                3'b010: begin // PRECHARGE
                    if (addr[10]) active <= 0;
                    else active[ba] <= 0;
                    if (remaining != 0 && (addr[10] || bank == ba)) remaining <= 0;
                end
                3'b011: begin // ACTIVATE
                    if (active[ba] || remaining != 0) protocol_error <= 1;
                    else begin
                        active[ba] <= 1;
                        rows[ba] <= addr;
                    end
                end
                3'b100, 3'b101: begin // WRITE / READ
                    if (!active[ba] || remaining != 0) protocol_error <= 1;
                    else begin
                        bank <= ba;
                        start_column <= addr[7:0];
                        length <= programmed_burst;
                        auto_close <= addr[10];
                        writing <= !we_n;
                        if (!we_n) begin
                            write_word({ba, rows[ba], addr[7:0]});
                            beat <= 1;
                            read_delay <= 0;
                            remaining <= single_write ? 4'd0 : programmed_burst - 1'b1;
                            if (addr[10] && (single_write || programmed_burst == 1)) active[ba] <= 0;
                        end else begin
                            beat <= 0;
                            read_delay <= cas_latency - 1'b1;
                            remaining <= programmed_burst;
                        end
                    end
                end
                3'b110: begin // BURST TERMINATE
                    remaining <= 0;
                    if (remaining != 0 && auto_close) active[bank] <= 0;
                end
                default: begin end
            endcase
        end
    end
endmodule
