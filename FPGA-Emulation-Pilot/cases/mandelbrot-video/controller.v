module VgaSram
  (input  clk_200,
   input  fifo_empty,
   input  [9:0] fifo_x_out,
   input  [9:0] fifo_y_out,
   input  [10:0] cursorX,
   input  [9:0] cursorY,
   input  [7:0] current_colormap,
   input  [7:0] fifo_data_out,
   input  [3:0] physical_state,
   input  [3:0] physical_next,
   input  [11:0] palette_rgb,
   output fifo_rd_en,
   output [18:0] ad,
   output [7:0] dio_out,
   output dio_drive,
   output write_pending,
   output h_visible,
   output v_visible,
   output we_n,
   output oe_n,
   output ce_n,
   output vga_hsync,
   output vga_vsync,
   output [3:0] vga_red,
   output [3:0] vga_green,
   output [3:0] vga_blue);
  reg [9:0] v_count_reg;
  reg [9:0] v_count_next;
  reg [10:0] h_count_reg;
  reg [10:0] h_count_next;
  wire v_sync_reg;
  wire h_sync_reg;
  wire v_sync_next;
  wire h_sync_next;
  wire h_end;
  wire v_end;
  wire [3:0] state_reg;
  wire [3:0] state_next;
  reg rw_state_reg;
  reg rw_state_next;
  wire [7:0] data_f2s_reg;
  wire [7:0] data_f2s_next;
  wire [18:0] addr_reg;
  wire [18:0] addr_next;
  wire [18:0] addr_calc;
  wire we_buf;
  wire oe_buf;
  wire tri_buf;
  wire we_reg;
  wire oe_reg;
  wire tri_reg;
  wire fifo_rd_en_reg;
  wire fifo_rd_en_next;
  wire [9:0] fifo_x_out_reg;
  wire [9:0] fifo_y_out_reg;
  wire [9:0] fifo_x_out_next;
  wire [9:0] fifo_y_out_next;
  wire [7:0] fifo_data_out_reg;
  wire [7:0] fifo_data_out_next;
  wire [11:0] rgb;
  wire [11:0] rgb_reg;
  wire n42_o;
  wire n43_o;
  wire n47_o;
  wire n48_o;
  wire n53_o;
  wire n55_o;
  wire n57_o;
  wire n59_o;
  wire n61_o;
  wire n63_o;
  wire n65_o;
  wire n67_o;
  wire n69_o;
  wire [9:0] n71_o;
  wire [9:0] n73_o;
  wire [10:0] n75_o;
  wire [9:0] n76_o;
  wire [10:0] n78_o;
  wire n80_o;
  wire n82_o;
  wire [7:0] n89_o;
  wire n91_o;
  wire [10:0] n92_o;
  reg [9:0] n94_o;
  reg [10:0] n96_o;
  reg [7:0] n98_o;
  reg [18:0] n100_o;
  wire n105_o;
  wire n107_o;
  wire n108_o;
  wire n110_o;
  wire n111_o;
  wire n112_o;
  wire n115_o;
  wire n118_o;
  wire n120_o;
  wire n122_o;
  wire n123_o;
  wire n125_o;
  wire n126_o;
  wire [9:0] n127_o;
  wire [9:0] n128_o;
  wire [7:0] n129_o;
  wire n130_o;
  wire n132_o;
  wire [9:0] n134_o;
  wire [9:0] n135_o;
  wire [7:0] n136_o;
  wire n141_o;
  wire n143_o;
  wire n145_o;
  wire n147_o;
  wire n149_o;
  wire n151_o;
  wire n153_o;
  wire n155_o;
  wire n157_o;
  wire n159_o;
  wire n162_o;
  wire n164_o;
  wire n166_o;
  wire [10:0] n167_o;
  reg n172_o;
  reg n179_o;
  reg n185_o;
  wire n191_o;
  wire [18:0] n193_o;
  wire [10:0] n195_o;
  wire [18:0] n197_o;
  wire [18:0] n198_o;
  wire [13:0] n200_o;
  wire [18:0] n202_o;
  wire [18:0] n203_o;
  wire [18:0] n204_o;
  wire [18:0] n205_o;
  wire n207_o;
  wire n209_o;
  wire n210_o;
  wire [18:0] n212_o;
  wire [10:0] n214_o;
  wire [18:0] n216_o;
  wire [18:0] n217_o;
  wire [13:0] n219_o;
  wire [18:0] n221_o;
  wire [18:0] n222_o;
  wire [18:0] n223_o;
  wire [18:0] n224_o;
  wire [18:0] n226_o;
  wire [18:0] n227_o;
  wire n231_o;
  wire n233_o;
  wire n234_o;
  wire n235_o;
  wire n239_o;
  wire n241_o;
  wire n242_o;
  wire n243_o;
  wire n247_o;
  wire n250_o;
  wire n253_o;
  wire n256_o;
  wire n259_o;
  wire n262_o;
  wire n265_o;
  wire n268_o;
  wire n271_o;
  wire n274_o;
  wire n277_o;
  wire [10:0] n279_o;
  reg [3:0] n280_o;
  wire n283_o;
  wire n286_o;
  wire n289_o;
  wire n292_o;
  wire n295_o;
  wire n298_o;
  wire n301_o;
  wire n304_o;
  wire n307_o;
  wire n310_o;
  wire n313_o;
  wire [10:0] n315_o;
  reg [3:0] n316_o;
  wire n319_o;
  wire n320_o;
  wire n324_o;
  wire n325_o;
  wire n329_o;
  wire n330_o;
  wire n333_o;
  wire n334_o;
  wire n336_o;
  wire n337_o;
  wire n338_o;
  wire [11:0] n339_o;
  localparam n340_o = 1'b0;
  wire n341_o;
  wire [3:0] n342_o;
  wire [3:0] n343_o;
  wire [3:0] n344_o;
  reg [9:0] n345_q;
  reg [10:0] n346_q;
  reg n347_q;
  reg n348_q;
  reg n349_q;
  reg [7:0] n350_q;
  reg [18:0] n351_q;
  reg n352_q;
  reg n353_q;
  reg n354_q;
  reg n355_q;
  reg [9:0] n356_q;
  reg [9:0] n357_q;
  reg [7:0] n358_q;
  reg [11:0] n359_q;
  assign fifo_rd_en = fifo_rd_en_reg; //(module output)
  assign ad = addr_reg; //(module output)
  assign dio_out = data_f2s_reg; //(module output)
  assign dio_drive = n341_o; //(module output)
  assign write_pending = n320_o; //(module output)
  assign h_visible = n325_o; //(module output)
  assign v_visible = n330_o; //(module output)
  assign we_n = we_reg; //(module output)
  assign oe_n = oe_reg; //(module output)
  assign ce_n = n340_o; //(module output)
  assign vga_hsync = h_sync_reg; //(module output)
  assign vga_vsync = v_sync_reg; //(module output)
  assign vga_red = n342_o; //(module output)
  assign vga_green = n343_o; //(module output)
  assign vga_blue = n344_o; //(module output)
  /* vgasram.vhd:48:16  */
  always @*
    v_count_reg = n345_q; // (isignal)
  initial
    v_count_reg = 10'b0000000000;
  /* vgasram.vhd:48:29  */
  always @*
    v_count_next = n94_o; // (isignal)
  initial
    v_count_next = 10'b0000000000;
  /* vgasram.vhd:49:16  */
  always @*
    h_count_reg = n346_q; // (isignal)
  initial
    h_count_reg = 11'b00000000000;
  /* vgasram.vhd:49:29  */
  always @*
    h_count_next = n96_o; // (isignal)
  initial
    h_count_next = 11'b00000000000;
  /* vgasram.vhd:52:16  */
  assign v_sync_reg = n347_q; // (signal)
  /* vgasram.vhd:52:28  */
  assign h_sync_reg = n348_q; // (signal)
  /* vgasram.vhd:53:16  */
  assign v_sync_next = n243_o; // (signal)
  /* vgasram.vhd:53:29  */
  assign h_sync_next = n235_o; // (signal)
  /* vgasram.vhd:56:16  */
  assign h_end = n43_o; // (signal)
  /* vgasram.vhd:56:23  */
  assign v_end = n48_o; // (signal)
  /* vgasram.vhd:60:16  */
  assign state_reg = n280_o; // (signal)
  /* vgasram.vhd:61:16  */
  assign state_next = n316_o; // (signal)
  /* vgasram.vhd:62:16  */
  always @*
    rw_state_reg = n349_q; // (isignal)
  initial
    rw_state_reg = 1'b0;
  /* vgasram.vhd:63:16  */
  always @*
    rw_state_next = n130_o; // (isignal)
  initial
    rw_state_next = 1'b0;
  /* vgasram.vhd:65:11  */
  assign data_f2s_reg = n350_q; // (signal)
  /* vgasram.vhd:65:25  */
  assign data_f2s_next = n98_o; // (signal)
  /* vgasram.vhd:67:11  */
  assign addr_reg = n351_q; // (signal)
  /* vgasram.vhd:67:21  */
  assign addr_next = n100_o; // (signal)
  /* vgasram.vhd:68:16  */
  assign addr_calc = n227_o; // (signal)
  /* vgasram.vhd:69:11  */
  assign we_buf = n172_o; // (signal)
  /* vgasram.vhd:69:19  */
  assign oe_buf = n179_o; // (signal)
  /* vgasram.vhd:69:27  */
  assign tri_buf = n185_o; // (signal)
  /* vgasram.vhd:70:11  */
  assign we_reg = n352_q; // (signal)
  /* vgasram.vhd:70:19  */
  assign oe_reg = n353_q; // (signal)
  /* vgasram.vhd:70:27  */
  assign tri_reg = n354_q; // (signal)
  /* vgasram.vhd:72:11  */
  assign fifo_rd_en_reg = n355_q; // (signal)
  /* vgasram.vhd:72:27  */
  assign fifo_rd_en_next = n132_o; // (signal)
  /* vgasram.vhd:73:16  */
  assign fifo_x_out_reg = n356_q; // (signal)
  /* vgasram.vhd:73:32  */
  assign fifo_y_out_reg = n357_q; // (signal)
  /* vgasram.vhd:74:16  */
  assign fifo_x_out_next = n134_o; // (signal)
  /* vgasram.vhd:74:33  */
  assign fifo_y_out_next = n135_o; // (signal)
  /* vgasram.vhd:75:16  */
  assign fifo_data_out_reg = n358_q; // (signal)
  /* vgasram.vhd:75:34  */
  assign fifo_data_out_next = n136_o; // (signal)
  /* vgasram.vhd:77:11  */
  assign rgb = n339_o; // (signal)
  /* vgasram.vhd:77:16  */
  assign rgb_reg = n359_q; // (signal)
  /* vgasram.vhd:109:40  */
  assign n42_o = h_count_reg == 11'b10000011111;
  /* vgasram.vhd:109:23  */
  assign n43_o = n42_o ? 1'b1 : 1'b0;
  /* vgasram.vhd:110:40  */
  assign n47_o = v_count_reg == 10'b1001110011;
  /* vgasram.vhd:110:23  */
  assign n48_o = n47_o ? 1'b1 : 1'b0;
  /* vgasram.vhd:124:9  */
  assign n53_o = state_reg == 4'b0000;
  /* vgasram.vhd:126:19  */
  assign n55_o = state_reg == 4'b0001;
  /* vgasram.vhd:128:19  */
  assign n57_o = state_reg == 4'b0010;
  /* vgasram.vhd:132:19  */
  assign n59_o = state_reg == 4'b0011;
  /* vgasram.vhd:134:19  */
  assign n61_o = state_reg == 4'b0100;
  /* vgasram.vhd:136:19  */
  assign n63_o = state_reg == 4'b0101;
  /* vgasram.vhd:140:19  */
  assign n65_o = state_reg == 4'b0110;
  /* vgasram.vhd:142:19  */
  assign n67_o = state_reg == 4'b0111;
  /* vgasram.vhd:144:19  */
  assign n69_o = state_reg == 4'b1000;
  /* vgasram.vhd:154:64  */
  assign n71_o = v_count_reg + 10'b0000000001;
  /* vgasram.vhd:151:33  */
  assign n73_o = v_end ? 10'b0000000000 : n71_o;
  /* vgasram.vhd:157:56  */
  assign n75_o = h_count_reg + 11'b00000000001;
  /* vgasram.vhd:149:26  */
  assign n76_o = h_end ? n73_o : v_count_reg;
  /* vgasram.vhd:149:26  */
  assign n78_o = h_end ? 11'b00000000000 : n75_o;
  /* vgasram.vhd:147:19  */
  assign n80_o = state_reg == 4'b1001;
  /* vgasram.vhd:163:37  */
  assign n82_o = rw_state_reg == 1'b1;
  /* vgasram.vhd:163:21  */
  assign n89_o = n82_o ? fifo_data_out_reg : 8'b00000000;
  /* vgasram.vhd:160:19  */
  assign n91_o = state_reg == 4'b1010;
  assign n92_o = {n91_o, n80_o, n69_o, n67_o, n65_o, n63_o, n61_o, n59_o, n57_o, n55_o, n53_o};
  /* vgasram.vhd:123:7  */
  always @*
    case (n92_o)
      11'b10000000000: n94_o = v_count_reg;
      11'b01000000000: n94_o = n76_o;
      11'b00100000000: n94_o = v_count_reg;
      11'b00010000000: n94_o = v_count_reg;
      11'b00001000000: n94_o = v_count_reg;
      11'b00000100000: n94_o = v_count_reg;
      11'b00000010000: n94_o = v_count_reg;
      11'b00000001000: n94_o = v_count_reg;
      11'b00000000100: n94_o = v_count_reg;
      11'b00000000010: n94_o = v_count_reg;
      11'b00000000001: n94_o = v_count_reg;
      default: n94_o = 10'bX;
    endcase
  /* vgasram.vhd:123:7  */
  always @*
    case (n92_o)
      11'b10000000000: n96_o = h_count_reg;
      11'b01000000000: n96_o = n78_o;
      11'b00100000000: n96_o = h_count_reg;
      11'b00010000000: n96_o = h_count_reg;
      11'b00001000000: n96_o = h_count_reg;
      11'b00000100000: n96_o = h_count_reg;
      11'b00000010000: n96_o = h_count_reg;
      11'b00000001000: n96_o = h_count_reg;
      11'b00000000100: n96_o = h_count_reg;
      11'b00000000010: n96_o = h_count_reg;
      11'b00000000001: n96_o = h_count_reg;
      default: n96_o = 11'bX;
    endcase
  /* vgasram.vhd:123:7  */
  always @*
    case (n92_o)
      11'b10000000000: n98_o = n89_o;
      11'b01000000000: n98_o = data_f2s_reg;
      11'b00100000000: n98_o = data_f2s_reg;
      11'b00010000000: n98_o = data_f2s_reg;
      11'b00001000000: n98_o = data_f2s_reg;
      11'b00000100000: n98_o = data_f2s_reg;
      11'b00000010000: n98_o = data_f2s_reg;
      11'b00000001000: n98_o = data_f2s_reg;
      11'b00000000100: n98_o = data_f2s_reg;
      11'b00000000010: n98_o = data_f2s_reg;
      11'b00000000001: n98_o = data_f2s_reg;
      default: n98_o = 8'bX;
    endcase
  /* vgasram.vhd:123:7  */
  always @*
    case (n92_o)
      11'b10000000000: n100_o = addr_calc;
      11'b01000000000: n100_o = addr_reg;
      11'b00100000000: n100_o = addr_reg;
      11'b00010000000: n100_o = addr_reg;
      11'b00001000000: n100_o = addr_reg;
      11'b00000100000: n100_o = addr_reg;
      11'b00000010000: n100_o = addr_reg;
      11'b00000001000: n100_o = addr_reg;
      11'b00000000100: n100_o = addr_reg;
      11'b00000000010: n100_o = addr_reg;
      11'b00000000001: n100_o = addr_reg;
      default: n100_o = 19'bX;
    endcase
  /* vgasram.vhd:185:32  */
  assign n105_o = state_reg == 4'b0000;
  /* vgasram.vhd:185:53  */
  assign n107_o = state_reg == 4'b0011;
  /* vgasram.vhd:185:39  */
  assign n108_o = n105_o | n107_o;
  /* vgasram.vhd:185:74  */
  assign n110_o = state_reg == 4'b0110;
  /* vgasram.vhd:185:60  */
  assign n111_o = n108_o | n110_o;
  /* vgasram.vhd:186:41  */
  assign n112_o = ~fifo_empty;
  /* vgasram.vhd:186:26  */
  assign n115_o = n112_o ? 1'b1 : 1'b0;
  /* vgasram.vhd:186:26  */
  assign n118_o = n112_o ? 1'b1 : 1'b0;
  /* vgasram.vhd:193:35  */
  assign n120_o = state_reg == 4'b0001;
  /* vgasram.vhd:193:56  */
  assign n122_o = state_reg == 4'b0100;
  /* vgasram.vhd:193:42  */
  assign n123_o = n120_o | n122_o;
  /* vgasram.vhd:193:77  */
  assign n125_o = state_reg == 4'b0111;
  /* vgasram.vhd:193:63  */
  assign n126_o = n123_o | n125_o;
  /* vgasram.vhd:193:17  */
  assign n127_o = n126_o ? fifo_x_out : fifo_x_out_reg;
  /* vgasram.vhd:193:17  */
  assign n128_o = n126_o ? fifo_y_out : fifo_y_out_reg;
  /* vgasram.vhd:193:17  */
  assign n129_o = n126_o ? fifo_data_out : fifo_data_out_reg;
  /* vgasram.vhd:185:17  */
  assign n130_o = n111_o ? n115_o : rw_state_reg;
  /* vgasram.vhd:185:17  */
  assign n132_o = n111_o ? n118_o : 1'b0;
  /* vgasram.vhd:185:17  */
  assign n134_o = n111_o ? fifo_x_out_reg : n127_o;
  /* vgasram.vhd:185:17  */
  assign n135_o = n111_o ? fifo_y_out_reg : n128_o;
  /* vgasram.vhd:185:17  */
  assign n136_o = n111_o ? fifo_data_out_reg : n129_o;
  /* vgasram.vhd:208:19  */
  assign n141_o = state_next == 4'b0000;
  /* vgasram.vhd:209:19  */
  assign n143_o = state_next == 4'b0001;
  /* vgasram.vhd:210:19  */
  assign n145_o = state_next == 4'b0010;
  /* vgasram.vhd:211:19  */
  assign n147_o = state_next == 4'b0011;
  /* vgasram.vhd:213:9  */
  assign n149_o = state_next == 4'b0100;
  /* vgasram.vhd:215:9  */
  assign n151_o = state_next == 4'b0101;
  /* vgasram.vhd:217:9  */
  assign n153_o = state_next == 4'b0110;
  /* vgasram.vhd:220:19  */
  assign n155_o = state_next == 4'b0111;
  /* vgasram.vhd:223:9  */
  assign n157_o = state_next == 4'b1000;
  /* vgasram.vhd:227:34  */
  assign n159_o = state_reg == 4'b1000;
  /* vgasram.vhd:227:21  */
  assign n162_o = n159_o ? 1'b0 : 1'b1;
  /* vgasram.vhd:226:19  */
  assign n164_o = state_next == 4'b1001;
  /* vgasram.vhd:232:19  */
  assign n166_o = state_next == 4'b1010;
  assign n167_o = {n166_o, n164_o, n157_o, n155_o, n153_o, n151_o, n149_o, n147_o, n145_o, n143_o, n141_o};
  /* vgasram.vhd:207:17  */
  always @*
    case (n167_o)
      11'b10000000000: n172_o = 1'b1;
      11'b01000000000: n172_o = 1'b1;
      11'b00100000000: n172_o = 1'b0;
      11'b00010000000: n172_o = 1'b0;
      11'b00001000000: n172_o = 1'b1;
      11'b00000100000: n172_o = 1'b1;
      11'b00000010000: n172_o = 1'b1;
      11'b00000001000: n172_o = 1'b1;
      11'b00000000100: n172_o = 1'b1;
      11'b00000000010: n172_o = 1'b1;
      11'b00000000001: n172_o = 1'b1;
      default: n172_o = 1'bX;
    endcase
  /* vgasram.vhd:207:17  */
  always @*
    case (n167_o)
      11'b10000000000: n179_o = 1'b1;
      11'b01000000000: n179_o = 1'b1;
      11'b00100000000: n179_o = 1'b1;
      11'b00010000000: n179_o = 1'b1;
      11'b00001000000: n179_o = 1'b1;
      11'b00000100000: n179_o = 1'b0;
      11'b00000010000: n179_o = 1'b0;
      11'b00000001000: n179_o = 1'b0;
      11'b00000000100: n179_o = 1'b1;
      11'b00000000010: n179_o = 1'b1;
      11'b00000000001: n179_o = 1'b1;
      default: n179_o = 1'bX;
    endcase
  /* vgasram.vhd:207:17  */
  always @*
    case (n167_o)
      11'b10000000000: n185_o = 1'b1;
      11'b01000000000: n185_o = n162_o;
      11'b00100000000: n185_o = 1'b0;
      11'b00010000000: n185_o = 1'b0;
      11'b00001000000: n185_o = 1'b1;
      11'b00000100000: n185_o = 1'b1;
      11'b00000010000: n185_o = 1'b1;
      11'b00000001000: n185_o = 1'b1;
      11'b00000000100: n185_o = 1'b1;
      11'b00000000010: n185_o = 1'b1;
      11'b00000000001: n185_o = 1'b1;
      default: n185_o = 1'bX;
    endcase
  /* vgasram.vhd:240:34  */
  assign n191_o = rw_state_reg == 1'b1;
  /* vgasram.vhd:243:113  */
  assign n193_o = {fifo_y_out_reg, 9'b000000000};
  /* vgasram.vhd:244:76  */
  assign n195_o = {1'b0, fifo_y_out_reg};
  /* vgasram.vhd:244:93  */
  assign n197_o = {n195_o, 8'b00000000};
  /* vgasram.vhd:244:58  */
  assign n198_o = n193_o + n197_o;
  /* vgasram.vhd:245:76  */
  assign n200_o = {4'b0000, fifo_y_out_reg};
  /* vgasram.vhd:245:93  */
  assign n202_o = {n200_o, 5'b00000};
  /* vgasram.vhd:245:58  */
  assign n203_o = n198_o + n202_o;
  /* vgasram.vhd:246:58  */
  assign n204_o = {9'b0, fifo_x_out_reg};  //  uext
  /* vgasram.vhd:246:58  */
  assign n205_o = n203_o + n204_o;
  /* vgasram.vhd:247:37  */
  assign n207_o = $unsigned(v_count_reg) < $unsigned(10'b1001011000);
  /* vgasram.vhd:247:60  */
  assign n209_o = $unsigned(h_count_reg) < $unsigned(11'b01100100000);
  /* vgasram.vhd:247:43  */
  assign n210_o = n209_o & n207_o;
  /* vgasram.vhd:249:103  */
  assign n212_o = {v_count_reg, 9'b000000000};
  /* vgasram.vhd:250:69  */
  assign n214_o = {1'b0, v_count_reg};
  /* vgasram.vhd:250:83  */
  assign n216_o = {n214_o, 8'b00000000};
  /* vgasram.vhd:250:51  */
  assign n217_o = n212_o + n216_o;
  /* vgasram.vhd:251:69  */
  assign n219_o = {4'b0000, v_count_reg};
  /* vgasram.vhd:251:83  */
  assign n221_o = {n219_o, 5'b00000};
  /* vgasram.vhd:251:51  */
  assign n222_o = n217_o + n221_o;
  /* vgasram.vhd:252:51  */
  assign n223_o = {8'b0, h_count_reg};  //  uext
  /* vgasram.vhd:252:51  */
  assign n224_o = n222_o + n223_o;
  /* vgasram.vhd:247:18  */
  assign n226_o = n210_o ? n224_o : 19'b0000000000000000000;
  /* vgasram.vhd:240:18  */
  assign n227_o = n191_o ? n205_o : n226_o;
  /* vgasram.vhd:258:46  */
  assign n231_o = $unsigned(h_count_reg) >= $unsigned(11'b01101001000);
  /* vgasram.vhd:259:46  */
  assign n233_o = $unsigned(h_count_reg) <= $unsigned(11'b01111000111);
  /* vgasram.vhd:259:29  */
  assign n234_o = n233_o & n231_o;
  /* vgasram.vhd:258:28  */
  assign n235_o = n234_o ? 1'b0 : 1'b1;
  /* vgasram.vhd:262:46  */
  assign n239_o = $unsigned(v_count_reg) >= $unsigned(10'b1001011001);
  /* vgasram.vhd:263:46  */
  assign n241_o = $unsigned(v_count_reg) <= $unsigned(10'b1001011100);
  /* vgasram.vhd:263:29  */
  assign n242_o = n241_o & n239_o;
  /* vgasram.vhd:262:28  */
  assign n243_o = n242_o ? 1'b0 : 1'b1;
  /* vgasram.vhd:267:12  */
  assign n247_o = physical_state == 4'b0000;
  /* vgasram.vhd:268:12  */
  assign n250_o = physical_state == 4'b0001;
  /* vgasram.vhd:269:12  */
  assign n253_o = physical_state == 4'b0010;
  /* vgasram.vhd:270:12  */
  assign n256_o = physical_state == 4'b0011;
  /* vgasram.vhd:271:12  */
  assign n259_o = physical_state == 4'b0100;
  /* vgasram.vhd:272:13  */
  assign n262_o = physical_state == 4'b0101;
  /* vgasram.vhd:273:13  */
  assign n265_o = physical_state == 4'b0110;
  /* vgasram.vhd:274:12  */
  assign n268_o = physical_state == 4'b1000;
  /* vgasram.vhd:275:12  */
  assign n271_o = physical_state == 4'b1001;
  /* vgasram.vhd:276:12  */
  assign n274_o = physical_state == 4'b1010;
  /* vgasram.vhd:277:12  */
  assign n277_o = physical_state == 4'b1011;
  assign n279_o = {n277_o, n274_o, n271_o, n268_o, n265_o, n262_o, n259_o, n256_o, n253_o, n250_o, n247_o};
  /* vgasram.vhd:266:9  */
  always @*
    case (n279_o)
      11'b10000000000: n280_o = 4'b0111;
      11'b01000000000: n280_o = 4'b0101;
      11'b00100000000: n280_o = 4'b0110;
      11'b00010000000: n280_o = 4'b0100;
      11'b00001000000: n280_o = 4'b1001;
      11'b00000100000: n280_o = 4'b1010;
      11'b00000010000: n280_o = 4'b1000;
      11'b00000001000: n280_o = 4'b0011;
      11'b00000000100: n280_o = 4'b0001;
      11'b00000000010: n280_o = 4'b0010;
      11'b00000000001: n280_o = 4'b0000;
      default: n280_o = 4'b0000;
    endcase
  /* vgasram.vhd:280:12  */
  assign n283_o = physical_next == 4'b0000;
  /* vgasram.vhd:281:12  */
  assign n286_o = physical_next == 4'b0001;
  /* vgasram.vhd:282:12  */
  assign n289_o = physical_next == 4'b0010;
  /* vgasram.vhd:283:12  */
  assign n292_o = physical_next == 4'b0011;
  /* vgasram.vhd:284:12  */
  assign n295_o = physical_next == 4'b0100;
  /* vgasram.vhd:285:13  */
  assign n298_o = physical_next == 4'b0101;
  /* vgasram.vhd:286:13  */
  assign n301_o = physical_next == 4'b0110;
  /* vgasram.vhd:287:12  */
  assign n304_o = physical_next == 4'b1000;
  /* vgasram.vhd:288:12  */
  assign n307_o = physical_next == 4'b1001;
  /* vgasram.vhd:289:12  */
  assign n310_o = physical_next == 4'b1010;
  /* vgasram.vhd:290:12  */
  assign n313_o = physical_next == 4'b1011;
  assign n315_o = {n313_o, n310_o, n307_o, n304_o, n301_o, n298_o, n295_o, n292_o, n289_o, n286_o, n283_o};
  /* vgasram.vhd:279:1  */
  always @*
    case (n315_o)
      11'b10000000000: n316_o = 4'b0111;
      11'b01000000000: n316_o = 4'b0101;
      11'b00100000000: n316_o = 4'b0110;
      11'b00010000000: n316_o = 4'b0100;
      11'b00001000000: n316_o = 4'b1001;
      11'b00000100000: n316_o = 4'b1010;
      11'b00000010000: n316_o = 4'b1000;
      11'b00000001000: n316_o = 4'b0011;
      11'b00000000100: n316_o = 4'b0001;
      11'b00000000010: n316_o = 4'b0010;
      11'b00000000001: n316_o = 4'b0000;
      default: n316_o = 4'b0000;
    endcase
  /* vgasram.vhd:292:40  */
  assign n319_o = rw_state_reg == 1'b1;
  /* vgasram.vhd:292:22  */
  assign n320_o = n319_o ? 1'b1 : 1'b0;
  /* vgasram.vhd:293:35  */
  assign n324_o = $unsigned(h_count_reg) < $unsigned(11'b01100100000);
  /* vgasram.vhd:293:18  */
  assign n325_o = n324_o ? 1'b1 : 1'b0;
  /* vgasram.vhd:294:35  */
  assign n329_o = $unsigned(v_count_reg) < $unsigned(10'b1001011000);
  /* vgasram.vhd:294:18  */
  assign n330_o = n329_o ? 1'b1 : 1'b0;
  /* vgasram.vhd:295:52  */
  assign n333_o = h_count_reg == cursorX;
  /* vgasram.vhd:295:81  */
  assign n334_o = v_count_reg == cursorY;
  /* vgasram.vhd:295:108  */
  assign n336_o = $unsigned(h_count_reg) < $unsigned(11'b01100100000);
  /* vgasram.vhd:295:92  */
  assign n337_o = n336_o & n334_o;
  /* vgasram.vhd:295:63  */
  assign n338_o = n333_o ^ n337_o;
  /* vgasram.vhd:295:33  */
  assign n339_o = n338_o ? 12'b111111111111 : palette_rgb;
  /* vgasram.vhd:307:17  */
  assign n341_o = ~tri_reg;
  /* vgasram.vhd:313:22  */
  assign n342_o = rgb_reg[11:8]; // extract
  /* vgasram.vhd:314:29  */
  assign n343_o = rgb_reg[7:4]; // extract
  /* vgasram.vhd:315:28  */
  assign n344_o = rgb_reg[3:0]; // extract
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n345_q <= v_count_next;
  initial
    n345_q = 10'b0000000000;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n346_q <= h_count_next;
  initial
    n346_q = 11'b00000000000;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n347_q <= v_sync_next;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n348_q <= h_sync_next;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n349_q <= rw_state_next;
  initial
    n349_q = 1'b0;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n350_q <= data_f2s_next;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n351_q <= addr_next;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n352_q <= we_buf;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n353_q <= oe_buf;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n354_q <= tri_buf;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n355_q <= fifo_rd_en_next;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n356_q <= fifo_x_out_next;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n357_q <= fifo_y_out_next;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n358_q <= fifo_data_out_next;
  /* vgasram.vhd:87:12  */
  always @(posedge clk_200)
    n359_q <= rgb;
endmodule

