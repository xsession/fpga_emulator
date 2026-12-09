// Minimal replacement design for pad and wiring bring-up.
module tangnano20k_design (
    input logic sim_reset,
    input logic [88:1] pads,
    output logic [88:1] drive,
    output logic [88:1] enable
);
    always_comb begin
        drive = '0;
        enable = '0;
        drive[15] = !(pads[88] && !sim_reset);
        enable[15] = 1;
    end
endmodule
