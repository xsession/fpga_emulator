module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,
                output wire [31:0] pins_out, pins_oe);
    wire [88:1] drive, enable;
    wire [88:1] pads = {84'b0, clk_a, 3'b0}; // QN88 pin 4
    tangnano20k_design fabric(.sim_reset(1'b0), .pads(pads), .drive(drive), .enable(enable));
    assign pins_out = {31'd0, drive[15]}; // Raw pad level of the active-low LED
    assign pins_oe = {31'd0, enable[15]};
endmodule
