// Yosys techmap from its generic ALM cells to Arria 10 atom names. It builds the packaged test netlists
// (tools/intel_netlist.py); a real design comes from Quartus. Block RAM comes from intel/bram_m20k.txt.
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

// M20K block RAM (memory_bram cell from intel/bram_m20k.txt): write port A, registered read port B.
module \$__A10_M20K (CLK1, A1ADDR, A1DATA, A1EN, B1ADDR, B1DATA, B1EN);
    parameter INIT = 0;
    parameter CFG_ABITS = 10;
    parameter CFG_DBITS = 20;
    input CLK1;
    input [CFG_ABITS-1:0] A1ADDR, B1ADDR;
    input [CFG_DBITS-1:0] A1DATA;
    input A1EN, B1EN;
    output [CFG_DBITS-1:0] B1DATA;
    twentynm_ram_block #(.operation_mode("dual_port"), .ram_block_type("M20K"),
        .port_a_address_width(CFG_ABITS), .port_a_data_width(CFG_DBITS),
        .port_b_address_width(CFG_ABITS), .port_b_data_width(CFG_DBITS),
        .port_b_address_clock("clock0"), .port_b_data_out_clock("none"),
        .mem_init_bits(INIT)) _TECHMAP_REPLACE_ (
        .clk0(CLK1), .portaaddr(A1ADDR), .portadatain(A1DATA), .portawe(A1EN),
        .portbaddr(B1ADDR), .portbre(B1EN), .portbdataout(B1DATA));
endmodule
// MLAB: 32 x 1 memory, clocked write, asynchronous read.
module MISTRAL_MLAB(input [4:0] A1ADDR, input A1DATA, A1EN, input CLK1, input [4:0] B1ADDR, output B1DATA);
    twentynm_mlab_cell #(.logical_ram_depth(32), .data_width(1), .address_width(5)) _TECHMAP_REPLACE_ (
        .clk0(CLK1), .portaaddr(A1ADDR), .portadatain(A1DATA), .ena0(A1EN), .portbaddr(B1ADDR), .portbdataout(B1DATA));
endmodule
// Variable-precision DSP blocks with every register bypassed (the fabric keeps the pipeline registers).
module MISTRAL_MUL27X27(input [26:0] A, input [26:0] B, output [53:0] Y);
    parameter A_SIGNED = 1;
    parameter B_SIGNED = 1;
    wire [63:0] result;
    twentynm_mac #(.operation_mode("m27x27"), .ax_width(27), .ay_scan_in_width(27), .result_a_width(64),
        .signed_max(A_SIGNED ? "true" : "false"), .signed_may(B_SIGNED ? "true" : "false")) _TECHMAP_REPLACE_ (
        .ax(A), .ay(B), .resulta(result));
    assign Y = result[53:0];
endmodule
module MISTRAL_MUL18X18(input [17:0] A, input [17:0] B, output [35:0] Y);
    parameter A_SIGNED = 1;
    parameter B_SIGNED = 1;
    wire [63:0] result;
    twentynm_mac #(.operation_mode("m18x18_full"), .ax_width(18), .ay_scan_in_width(18), .result_a_width(36),
        .signed_max(A_SIGNED ? "true" : "false"), .signed_may(B_SIGNED ? "true" : "false")) _TECHMAP_REPLACE_ (
        .ax({9'd0, A}), .ay({9'd0, B}), .resulta(result));
    assign Y = result[35:0];
endmodule
module MISTRAL_MUL9X9(input [8:0] A, input [8:0] B, output [17:0] Y);
    parameter A_SIGNED = 1;
    parameter B_SIGNED = 1;
    wire [63:0] result;
    // Arria 10 has no 9 x 9 mode: an 18 x 18 multiplier on the widened operands
    twentynm_mac #(.operation_mode("m18x18_full"), .ax_width(9), .ay_scan_in_width(9), .result_a_width(18),
        .signed_max(A_SIGNED ? "true" : "false"), .signed_may(B_SIGNED ? "true" : "false")) _TECHMAP_REPLACE_ (
        .ax({18'd0, A}), .ay({18'd0, B}), .resulta(result));
    assign Y = result[17:0];
endmodule
