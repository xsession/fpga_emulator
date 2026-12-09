// The pinned image gives every port the same rising clock, shared address,
// EN=1, WE=0, RESET=0, ADDR[8]=0, INIT_A=0 and no extra output register.
module s6_design(input wire clk, input wire [7:0] address, input wire [3:0] palette,
                 output logic [11:0] rgb);
    logic [17:0] memory [0:13*512-1];
    logic [7:0] sampled_address;
    logic sampled = 0;
    initial begin
        string directory;
        if (!$value$plusargs("fpga_asset_dir=%s", directory)) directory = ".";
        $readmemh({directory, "/s6_palettes.hex"}, memory);
    end
    always @(posedge clk) begin
        sampled <= 1;
        sampled_address <= address;
    end
    always_comb begin
        rgb = 12'd0;
        if (sampled && palette < 13)
            rgb = memory[{palette, 1'b0, sampled_address}][11:0];
    end
endmodule
