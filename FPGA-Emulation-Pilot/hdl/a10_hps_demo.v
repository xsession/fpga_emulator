// Avalon-MM slave for the Arria 10 HPS bridge demo (cases/arria10-hps-bridge). Every read has one cycle
// of latency (readdatavalid); waitrequest stays low. Byte addresses:
//   0x0000 ID 0xA10C0DE1            0x0004 scratch (byte enables)
//   0x0008 multiplier operand A     0x000C operand B (signed 18 bit)
//   0x0010 product bits 31:0        0x0014 product bits 35:32, sign extended   (DSP block)
//   0x0018 fabric cycle counter     0x001C timer reload (0 stops it)
//   0x0020 interrupt status (write 1 to clear)   0x0024 interrupt enable
//   0x0028 timer expiries           0x002C table[operand A bits 4:0]
//   0x0100-0x017C table, 32 x 8 bit, asynchronous read (MLAB)
//   0x1000-0x1FFC RAM, 1024 x 32 bit with byte enables (M20K)
// irq[0] is the timer interrupt: set when the timer reaches zero, held until cleared.
module a10_hps_demo(
    input             clk,
    input             reset,
    input      [20:0] address,
    input             read,
    input             write,
    input      [31:0] writedata,
    input      [3:0]  byteenable,
    output     [31:0] readdata,
    output            waitrequest,
    output reg        readdatavalid,
    output     [31:0] irq
);
    assign waitrequest = 1'b0;

    wire reg_sel   = address[20:8]  == 13'h0000;
    wire table_sel = address[20:8]  == 13'h0001 && address[7] == 1'b0;
    wire ram_sel   = address[20:12] == 9'h001;
    wire [5:0] reg_index = address[7:2];

    reg [31:0] scratch, counter, timer_load, timer_count, expiries;
    reg signed [17:0] op_a, op_b;
    reg signed [35:0] product;
    reg irq_status, irq_enable;

    // MLAB lookup table: clocked write, asynchronous read
    reg [7:0] table_mem [0:31];
    wire [7:0] table_out = table_mem[op_a[4:0]];
    always @(posedge clk)
        if (write && table_sel && byteenable[0])
            table_mem[address[6:2]] <= writedata[7:0];

    // M20K RAM: one 8-bit memory per byte lane, registered read
    reg [7:0] ram0 [0:1023];
    reg [7:0] ram1 [0:1023];
    reg [7:0] ram2 [0:1023];
    reg [7:0] ram3 [0:1023];
    reg [31:0] ram_q;
    // Block RAM powers up as zero. The MLAB table has no initial value (Yosys maps initialised LUT RAM
    // to registers), so software writes it before use.
    integer n;
    initial begin
        for (n = 0; n < 1024; n = n + 1) begin ram0[n] = 0; ram1[n] = 0; ram2[n] = 0; ram3[n] = 0; end
        ram_q = 0;
    end
    wire [9:0] ram_addr = address[11:2];
    always @(posedge clk) begin
        if (write && ram_sel && byteenable[0]) ram0[ram_addr] <= writedata[7:0];
        if (write && ram_sel && byteenable[1]) ram1[ram_addr] <= writedata[15:8];
        if (write && ram_sel && byteenable[2]) ram2[ram_addr] <= writedata[23:16];
        if (write && ram_sel && byteenable[3]) ram3[ram_addr] <= writedata[31:24];
        if (read && ram_sel)
            ram_q <= {ram3[ram_addr], ram2[ram_addr], ram1[ram_addr], ram0[ram_addr]};
    end

    always @(posedge clk)
        product <= op_a * op_b;

    reg [31:0] reg_q;
    reg ram_read;
    always @(posedge clk) begin
        if (reset) begin
            scratch <= 0; counter <= 0; timer_load <= 0; timer_count <= 0; expiries <= 0;
            op_a <= 0; op_b <= 0; irq_status <= 0; irq_enable <= 0;
            readdatavalid <= 0; ram_read <= 0; reg_q <= 0;
        end else begin
            counter <= counter + 1;
            readdatavalid <= read;
            ram_read <= read && ram_sel;

            if (timer_load != 0) begin
                if (timer_count <= 1) begin
                    timer_count <= timer_load;
                    irq_status <= 1'b1;
                    expiries <= expiries + 1;
                end else
                    timer_count <= timer_count - 1;
            end

            if (write && reg_sel) case (reg_index)
                6'h01: begin
                    if (byteenable[0]) scratch[7:0]   <= writedata[7:0];
                    if (byteenable[1]) scratch[15:8]  <= writedata[15:8];
                    if (byteenable[2]) scratch[23:16] <= writedata[23:16];
                    if (byteenable[3]) scratch[31:24] <= writedata[31:24];
                end
                6'h02: op_a <= writedata[17:0];
                6'h03: op_b <= writedata[17:0];
                6'h07: begin timer_load <= writedata; timer_count <= writedata; end
                6'h08: if (writedata[0]) irq_status <= 1'b0;
                6'h09: irq_enable <= writedata[0];
                default: ;
            endcase

            if (read) case (reg_index)
                6'h00: reg_q <= 32'hA10C0DE1;
                6'h01: reg_q <= scratch;
                6'h02: reg_q <= {{14{op_a[17]}}, op_a};
                6'h03: reg_q <= {{14{op_b[17]}}, op_b};
                6'h04: reg_q <= product[31:0];
                6'h05: reg_q <= {{28{product[35]}}, product[35:32]};
                6'h06: reg_q <= counter;
                6'h07: reg_q <= timer_load;
                6'h08: reg_q <= {31'd0, irq_status};
                6'h09: reg_q <= {31'd0, irq_enable};
                6'h0A: reg_q <= expiries;
                6'h0B: reg_q <= {24'd0, table_out};
                default: reg_q <= 32'd0;
            endcase
        end
    end

    assign readdata = ram_read ? ram_q : reg_q;
    assign irq = {31'd0, irq_status & irq_enable};
endmodule
