// Behavioural models of Gowin hard blocks as the configuration image describes them.
// Written from the published primitive descriptions; not taken from vendor simulation sources.

// One 18 Kbit block RAM with its two physical ports. The array is 1,024 words of 18 bits:
// two bytes of eight data bits, each followed by its ninth (parity) bit. A port sees it
// 18, 9, 4, 2 or 1 bits wide; the 16 and 8 bit primitives are the 18 and 9 bit ones without
// the ninth bits. Address bit 0 is the lowest bit address, so an 18-bit port uses AD[13:4]
// and takes AD[1:0] as its two byte enables unless the image fixes them on.
module gw_bsram #(
    parameter WIDTH_A = 18, WIDTH_B = 18,
    parameter REG_A = 0, REG_B = 0,              // 1: output register after the read latch
    parameter MODE_A = 0, MODE_B = 0,            // on a write the latch keeps its value (0), takes the new word (1) or the old one (2)
    parameter BYTES_A = 2'b00, BYTES_B = 2'b00,  // 1: that byte is always written
    parameter CS_A = 3'b000, CS_B = 3'b000,      // block select value the port answers to
    parameter ASYNC_RESET = 0,
    parameter [20479:0] INIT = 20480'd0   // 1,024 words, each in five hex digits
) (
    input CLKA, CEA, OCEA, RESETA, WREA, input [2:0] BLKSELA, input [13:0] ADA, input [17:0] DIA, output [17:0] DOA,
    input CLKB, CEB, OCEB, RESETB, WREB, input [2:0] BLKSELB, input [13:0] ADB, input [17:0] DIB, output [17:0] DOB);
    reg [17:0] mem [0:1023];
    reg [17:0] latch_a, out_a, latch_b, out_b;
    integer n;
    initial begin
        for (n = 0; n < 1024; n = n + 1) mem[n] = INIT[n * 20 +: 18];
        latch_a = 0; out_a = 0; latch_b = 0; out_b = 0;
    end

    // position of bit `index` of a port word inside its 18-bit array word
    function automatic integer place(input integer width, input [3:0] low, input integer index);
        integer data;
        begin
            if (width == 18) place = index;
            else if (width == 9) place = (low[3] ? 9 : 0) + index;
            else begin
                data = (width == 4 ? {28'd0, low[3:2], 2'd0} : width == 2 ? {28'd0, low[3:1], 1'd0} : {28'd0, low}) + index;
                place = data + (data >= 8 ? 1 : 0);
            end
        end
    endfunction

    function automatic [17:0] fetch(input integer width, input [13:0] address);
        integer i;
        reg [17:0] word;
        begin
            word = mem[address[13:4]];
            fetch = 0;
            for (i = 0; i < width; i = i + 1) fetch[i] = word[place(width, address[3:0], i)];
        end
    endfunction

    function automatic [17:0] merged(input integer width, input [13:0] address, input [17:0] data, input [1:0] fixed);
        integer i;
        begin
            merged = mem[address[13:4]];
            for (i = 0; i < width; i = i + 1)
                if (width != 18 || fixed[i / 9] || address[i / 9]) merged[place(width, address[3:0], i)] = data[i];
        end
    endfunction

    wire on_a = CEA && BLKSELA == CS_A, on_b = CEB && BLKSELB == CS_B;
    wire clear_a = ASYNC_RESET && RESETA, clear_b = ASYNC_RESET && RESETB;

    always @(posedge CLKA or posedge clear_a)
        if (clear_a) begin latch_a <= 0; out_a <= 0; end
        else begin
            if (RESETA) begin latch_a <= 0; out_a <= 0; end
            else begin
                if (on_a && WREA) begin
                    mem[ADA[13:4]] <= merged(WIDTH_A, ADA, DIA, BYTES_A);
                    if (MODE_A == 1) latch_a <= DIA & ((18'd1 << WIDTH_A) - 18'd1);
                    else if (MODE_A == 2) latch_a <= fetch(WIDTH_A, ADA);
                end else if (on_a) latch_a <= fetch(WIDTH_A, ADA);
                if (OCEA) out_a <= latch_a;
            end
        end

    always @(posedge CLKB or posedge clear_b)
        if (clear_b) begin latch_b <= 0; out_b <= 0; end
        else begin
            if (RESETB) begin latch_b <= 0; out_b <= 0; end
            else begin
                if (on_b && WREB) begin
                    mem[ADB[13:4]] <= merged(WIDTH_B, ADB, DIB, BYTES_B);
                    if (MODE_B == 1) latch_b <= DIB & ((18'd1 << WIDTH_B) - 18'd1);
                    else if (MODE_B == 2) latch_b <= fetch(WIDTH_B, ADB);
                end else if (on_b) latch_b <= fetch(WIDTH_B, ADB);
                if (OCEB) out_b <= latch_b;
            end
        end

    assign DOA = REG_A ? out_a : latch_a;
    assign DOB = REG_B ? out_b : latch_b;
endmodule

// A 9 x 9 or 18 x 18 multiplier of a DSP block with all of its registers bypassed.
// ASIGN and BSIGN say whether an operand is two's complement.
module gw_mult #(parameter WIDTH = 18) (
    input [WIDTH-1:0] A, B, input ASIGN, BSIGN, output [2*WIDTH-1:0] DOUT);
    wire [2*WIDTH-1:0] a = {{WIDTH{ASIGN & A[WIDTH-1]}}, A};
    wire [2*WIDTH-1:0] b = {{WIDTH{BSIGN & B[WIDTH-1]}}, B};
    assign DOUT = a * b;
endmodule

// Lock of a PLL whose output clock is supplied from outside the design:
// high from the eighth rising edge of the input clock after reset is released.
module gw_pll_lock (input CLKIN, RESET, RESET_P, output LOCK);
    reg [3:0] edges = 0;
    always @(posedge CLKIN or posedge RESET) begin
        if (RESET) edges <= 0;
        else if (RESET_P) edges <= 0;
        else if (!edges[3]) edges <= edges + 4'd1;
    end
    assign LOCK = edges[3];
endmodule
