// Open functional models of the Arria 10 (20 nm) atoms that a Quartus post-fit
// netlist uses for plain logic. They follow the adaptive logic module as the
// open Cyclone V description in Yosys documents it. They have not been
// compared with the Quartus simulation library. Shared-arithmetic and
// extended-LUT modes, PLLs and transceivers are not modelled. The M20K, MLAB and DSP
// models at the end cover the configurations intel/alm_to_twentynm.v produces; their
// port and parameter names follow the atom naming but were not checked against a
// Quartus netlist.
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

// M20K block RAM, simple dual-port: port A writes on clk0, port B reads on clk0 into its output register
// (port_b_data_out_clock "none": one cycle of latency). A read of the address being written returns the
// old data. mem_init_bits is the initial content, word 0 in the low bits.
module twentynm_ram_block(clk0, clk1, ena0, ena1, ena2, ena3, clr0, clr1,
                          portaaddr, portadatain, portawe, portare, portabyteenamasks, portaaddrstall,
                          portbaddr, portbdatain, portbwe, portbre, portbbyteenamasks, portbaddrstall,
                          portadataout, portbdataout, eccstatus);
    parameter operation_mode = "dual_port";
    parameter ram_block_type = "M20K";
    parameter port_a_address_width = 10;
    parameter port_a_data_width = 20;
    parameter port_b_address_width = 10;
    parameter port_b_data_width = 20;
    parameter port_b_address_clock = "clock0";
    parameter port_b_data_out_clock = "none";
    parameter mem_init_bits = 0;
    parameter logical_ram_name = "";
    parameter lpm_type = "twentynm_ram_block";
    localparam AW = port_a_address_width;
    localparam DW = port_a_data_width;
    input clk0, clk1, ena0, ena1, ena2, ena3, clr0, clr1;
    input [AW-1:0] portaaddr, portbaddr;
    input [DW-1:0] portadatain, portbdatain;
    input portawe, portare, portbwe, portbre, portaaddrstall, portbaddrstall;
    input [3:0] portabyteenamasks, portbbyteenamasks;
    output [DW-1:0] portadataout;
    output reg [DW-1:0] portbdataout;
    output [1:0] eccstatus;
    reg [DW-1:0] mem [0:(1 << AW) - 1];
    integer i;
    initial begin
        for (i = 0; i < (1 << AW); i = i + 1)
            mem[i] = mem_init_bits >> (i * DW);
        portbdataout = 0;
    end
    always @(posedge clk0) begin
        if (portawe) mem[portaaddr] <= portadatain;
        if (portbre) portbdataout <= mem[portbaddr];
    end
    assign portadataout = 0;
    assign eccstatus = 2'b00;
endmodule

// MLAB used as a 32 x data_width memory: write on clk0 when ena0, asynchronous read.
module twentynm_mlab_cell(clk0, clk1, ena0, ena1, ena2, clr, portaaddr, portadatain, portbaddr, portbdataout);
    parameter logical_ram_depth = 32;
    parameter data_width = 1;
    parameter address_width = 5;
    parameter mem_init0 = 0;
    parameter lpm_type = "twentynm_mlab_cell";
    input clk0, clk1, ena0, ena1, ena2, clr;
    input [address_width-1:0] portaaddr, portbaddr;
    input [data_width-1:0] portadatain;
    output [data_width-1:0] portbdataout;
    reg [data_width-1:0] mem [0:logical_ram_depth - 1];
    integer i;
    initial for (i = 0; i < logical_ram_depth; i = i + 1) mem[i] = mem_init0 >> (i * data_width);
    always @(posedge clk0) if (ena0) mem[portaaddr] <= portadatain;
    assign portbdataout = mem[portbaddr];
endmodule

// Variable-precision DSP block with all input, pipeline and output registers bypassed:
// "m27x27" multiplies ax by ay (27 bits), "m18x18_full" the low 18 bits of each. The operands are signed
// when signed_max / signed_may are "true".
module twentynm_mac(ax, ay, az, bx, by, bz, clk, ena, aclr, resulta, resultb);
    parameter operation_mode = "m27x27";
    parameter ax_width = 27;
    parameter ay_scan_in_width = 27;
    parameter result_a_width = 64;
    parameter signed_max = "true";
    parameter signed_may = "true";
    parameter lpm_type = "twentynm_mac";
    input [26:0] ax, ay;
    input [25:0] az;
    input [17:0] bx, by, bz;
    input [2:0] clk, ena;
    input [1:0] aclr;
    output [63:0] resulta;
    output [36:0] resultb;
    localparam W = (operation_mode == "m27x27") ? 27 : 18;
    wire [W-1:0] a = ax[W-1:0];
    wire [W-1:0] b = ay[W-1:0];
    // only the operand bits the mode uses; narrower operands arrive zero- or sign-extended by the map
    wire signed [63:0] a_ext = (signed_max == "true") ? {{(64-ax_width){a[ax_width-1]}}, a[ax_width-1:0]}
                                                      : {{(64-ax_width){1'b0}}, a[ax_width-1:0]};
    wire signed [63:0] b_ext = (signed_may == "true") ? {{(64-ay_scan_in_width){b[ay_scan_in_width-1]}}, b[ay_scan_in_width-1:0]}
                                                      : {{(64-ay_scan_in_width){1'b0}}, b[ay_scan_in_width-1:0]};
    assign resulta = a_ext * b_ext;
    assign resultb = 37'd0;
endmodule
