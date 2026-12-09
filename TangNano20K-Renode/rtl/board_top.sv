// The three buses use package pin numbers as indices. Unused outputs have OE = 0.
module board_top (
    input  logic         sim_reset,
    input  logic [88:1]  pads,
    output logic [88:1]  drive,
    output logic [88:1]  enable
);
    tangnano20k_design fpga_rtl (
        .sim_reset(sim_reset), .pads(pads), .drive(drive), .enable(enable)
    );
endmodule
