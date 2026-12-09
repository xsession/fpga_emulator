// Functional asynchronous SRAM. Address/data must meet the device's setup
// and hold requirements. Timing margins and analog behavior are outside this model.
module async_sram #(
    parameter int ADDRESS_BITS = 19,
    parameter int WIDTH = 8,
    parameter bit FILL_KNOWN = 0,
    parameter string INIT_FILE = ""
) (
    input wire [ADDRESS_BITS-1:0] address,
    input wire ce_n, oe_n, we_n,
    input wire [WIDTH-1:0] bus_value, bus_known,
    output wire [WIDTH-1:0] data_out, data_enable, data_known
);
    localparam int DEPTH = 1 << ADDRESS_BITS;
    logic [WIDTH-1:0] memory [0:DEPTH-1];
    logic [WIDTH-1:0] defined [0:DEPTH-1];
    logic [WIDTH-1:0] write_data, write_known;
    logic [ADDRESS_BITS-1:0] write_address;
    wire writing = !ce_n && !we_n;
    wire reading = !ce_n && we_n && !oe_n;

    initial begin
        for (int i = 0; i < DEPTH; i++) begin
            memory[i] = '0;
            defined[i] = {WIDTH{FILL_KNOWN || INIT_FILE != ""}};
        end
        // Supply a complete image when INIT_FILE is set.
        if (INIT_FILE != "") begin
            string directory;
            if (!$value$plusargs("fpga_asset_dir=%s", directory)) directory = ".";
            $readmemh({directory, "/", INIT_FILE}, memory);
        end
    end

    // Keep the last address and bus value while the write window is open.
    // Either WE or CE ending the window commits exactly one location.
    always_latch begin
        if (writing) begin
            write_address = address;
            write_data = bus_value;
            write_known = bus_known;
        end
    end
    always @(negedge writing) begin
        memory[write_address] <= write_data;
        defined[write_address] <= write_known;
    end
    assign data_enable = {WIDTH{reading}};
    assign data_out = memory[address];
    assign data_known = defined[address];
endmodule
