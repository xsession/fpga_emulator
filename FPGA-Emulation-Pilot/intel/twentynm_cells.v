// Open functional models of the Arria 10 (20 nm) atoms that a Quartus post-fit
// netlist uses for plain logic. They follow the adaptive logic module as the
// open Cyclone V description in Yosys documents it. They have not been
// compared with the Quartus simulation library. Shared-arithmetic and
// extended-LUT modes, memories, DSP blocks, PLLs and transceivers are not modelled.
module twentynm_lcell_comb(input dataa, datab, datac, datad, datae, dataf, datag, cin, sharein,
                           output combout, sumout, cout, shareout);
    parameter [63:0] lut_mask = 64'h0;
    parameter shared_arith = "off";
    parameter extended_lut = "off";
    parameter dont_touch = "off";
    parameter lpm_type = "twentynm_lcell_comb";
    wire q0 = lut_mask[{2'b00, datad, datac, datab, dataa}];
    wire q1 = lut_mask[{2'b10, dataf, datac, datab, dataa}];
    assign combout = lut_mask[{dataf, datae, datad, datac, datab, dataa}];
    assign {cout, sumout} = {1'b0, q0} + {1'b0, !q1} + {1'b0, cin};
    assign shareout = 1'b0;
endmodule

// Register with asynchronous clear and preset (both active low), clock enable,
// synchronous clear and synchronous load. It powers up low unless power_up is "high".
module dffeas(input d, clk, clrn, prn, ena, asdata, aload, sclr, sload, output reg q);
    parameter [31:0] power_up = "low";
    parameter is_wysiwyg = "false";
    parameter lpm_type = "dffeas";
    initial q = (power_up == "high");
    always @(posedge clk or negedge clrn or negedge prn)
        if (!clrn) q <= 1'b0;
        else if (!prn) q <= 1'b1;
        else if (ena) begin
            if (sclr) q <= 1'b0;
            else if (sload) q <= asdata;
            else q <= d;
        end
endmodule

module twentynm_io_ibuf(input i, ibar, dynamicterminationcontrol, output o);
    parameter bus_hold = "false";
    parameter simulate_z_as = "z";
    parameter differential_mode = "false";
    parameter lpm_type = "twentynm_io_ibuf";
    assign o = i;
endmodule

module twentynm_io_obuf(input i, oe, dynamicterminationcontrol, output o, obar);
    parameter bus_hold = "false";
    parameter open_drain_output = "false";
    parameter shift_series_termination_control = "false";
    parameter lpm_type = "twentynm_io_obuf";
    assign o = i;
    assign obar = ~i;
endmodule

module twentynm_clkena(input inclk, ena, enaout_unused, output outclk, enaout);
    parameter clock_type = "auto";
    parameter ena_register_mode = "always enabled";
    parameter lpm_type = "twentynm_clkena";
    assign outclk = inclk;
    assign enaout = 1'b1;
endmodule
