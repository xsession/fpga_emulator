// Yosys techmap from its generic ALM cells to Arria 10 atom names. It only
// builds the packaged test netlist; a real design comes from Quartus.
module MISTRAL_ALUT6(input A, B, C, D, E, F, output Q);
    parameter [63:0] LUT = 64'h0;
    twentynm_lcell_comb #(.lut_mask(LUT), .shared_arith("off"), .extended_lut("off")) _TECHMAP_REPLACE_ (
        .dataa(A), .datab(B), .datac(C), .datad(D), .datae(E), .dataf(F), .datag(1'b1), .cin(1'b0), .sharein(1'b0), .combout(Q));
endmodule
module MISTRAL_ALUT5(input A, B, C, D, E, output Q);
    parameter [31:0] LUT = 32'h0;
    twentynm_lcell_comb #(.lut_mask({2{LUT}}), .shared_arith("off"), .extended_lut("off")) _TECHMAP_REPLACE_ (
        .dataa(A), .datab(B), .datac(C), .datad(D), .datae(E), .dataf(1'b1), .datag(1'b1), .cin(1'b0), .sharein(1'b0), .combout(Q));
endmodule
module MISTRAL_ALUT4(input A, B, C, D, output Q);
    parameter [15:0] LUT = 16'h0;
    twentynm_lcell_comb #(.lut_mask({4{LUT}}), .shared_arith("off"), .extended_lut("off")) _TECHMAP_REPLACE_ (
        .dataa(A), .datab(B), .datac(C), .datad(D), .datae(1'b1), .dataf(1'b1), .datag(1'b1), .cin(1'b0), .sharein(1'b0), .combout(Q));
endmodule
module MISTRAL_ALUT3(input A, B, C, output Q);
    parameter [7:0] LUT = 8'h0;
    twentynm_lcell_comb #(.lut_mask({8{LUT}}), .shared_arith("off"), .extended_lut("off")) _TECHMAP_REPLACE_ (
        .dataa(A), .datab(B), .datac(C), .datad(1'b1), .datae(1'b1), .dataf(1'b1), .datag(1'b1), .cin(1'b0), .sharein(1'b0), .combout(Q));
endmodule
module MISTRAL_ALUT2(input A, B, output Q);
    parameter [3:0] LUT = 4'h0;
    twentynm_lcell_comb #(.lut_mask({16{LUT}}), .shared_arith("off"), .extended_lut("off")) _TECHMAP_REPLACE_ (
        .dataa(A), .datab(B), .datac(1'b1), .datad(1'b1), .datae(1'b1), .dataf(1'b1), .datag(1'b1), .cin(1'b0), .sharein(1'b0), .combout(Q));
endmodule
module MISTRAL_NOT(input A, output Q);
    twentynm_lcell_comb #(.lut_mask(64'h5555555555555555), .shared_arith("off"), .extended_lut("off")) _TECHMAP_REPLACE_ (
        .dataa(A), .datab(1'b1), .datac(1'b1), .datad(1'b1), .datae(1'b1), .dataf(1'b1), .datag(1'b1), .cin(1'b0), .sharein(1'b0), .combout(Q));
endmodule
module MISTRAL_ALUT_ARITH(input A, B, C, D0, D1, CI, output SO, CO);
    parameter [15:0] LUT0 = 16'h0;
    parameter [15:0] LUT1 = 16'h0;
    twentynm_lcell_comb #(.lut_mask({16'd0, LUT1, 16'd0, LUT0}), .shared_arith("off"), .extended_lut("off")) _TECHMAP_REPLACE_ (
        .dataa(A), .datab(B), .datac(C), .datad(D0), .datae(1'b1), .dataf(D1), .datag(1'b1), .cin(CI), .sharein(1'b0), .sumout(SO), .cout(CO));
endmodule
module MISTRAL_FF(input DATAIN, CLK, ACLR, ENA, SCLR, SLOAD, SDATA, output Q);
    dffeas #(.power_up("low"), .is_wysiwyg("true")) _TECHMAP_REPLACE_ (
        .d(DATAIN), .clk(CLK), .clrn(ACLR), .prn(1'b1), .ena(ENA), .asdata(SDATA), .aload(1'b0), .sclr(SCLR), .sload(SLOAD), .q(Q));
endmodule
module MISTRAL_IB(input PAD, output O);
    twentynm_io_ibuf _TECHMAP_REPLACE_ (.i(PAD), .ibar(1'b0), .dynamicterminationcontrol(1'b0), .o(O));
endmodule
module MISTRAL_OB(output PAD, input I);
    twentynm_io_obuf _TECHMAP_REPLACE_ (.i(I), .oe(1'b1), .dynamicterminationcontrol(1'b0), .o(PAD));
endmodule
module MISTRAL_CLKBUF(input A, output Q);
    twentynm_clkena #(.clock_type("global clock"), .ena_register_mode("always enabled")) _TECHMAP_REPLACE_ (
        .inclk(A), .ena(1'b1), .enaout_unused(1'b0), .outclk(Q));
endmodule
