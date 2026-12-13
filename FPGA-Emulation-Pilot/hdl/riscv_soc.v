// A small microcontroller inside the FPGA: a RISC-V processor (PicoRV32, RV32IM), 8 KB of memory that holds the
// program, a UART, four LEDs and a cycle counter. tools/soft_mcu.py compiles the program and writes the memory.
//
//   0x00000000  memory, the program starts at 0
//   0x10000000  UART data: write to send; read takes the received byte, bit 8 is set when there is one
//   0x10000004  UART status: bit 0 a byte was received, bit 1 the transmitter is busy
//   0x10000008  LEDs (bits 3:0)
//   0x1000000C  clock cycles since the start (read only)
//
// 115200 baud, 8N1: DIV is the clock divided by the baud rate.
module riscv_soc #(parameter DIV = 868) (
    input clk, input rx, output tx, output reg [3:0] led);
    // The processor waits until the configured memory has settled after start-up.
    reg [4:0] started = 0;
    wire resetn = started[4];
    always @(posedge clk) if (!resetn) started <= started + 1;

    wire valid, trap;
    reg ready = 0;
    wire [31:0] address, wdata;
    wire [3:0] wstrb;
    wire [31:0] memory;
    reg [31:0] device = 0;
    reg from_device = 0;
    picorv32 #(.STACKADDR(32'h2000), .ENABLE_MUL(1), .ENABLE_DIV(1), .BARREL_SHIFTER(1), .ENABLE_COUNTERS64(0),
               .CATCH_MISALIGN(0), .CATCH_ILLINSN(1)) cpu (
        .clk(clk), .resetn(resetn), .trap(trap), .mem_valid(valid), .mem_ready(ready), .mem_addr(address),
        .mem_wdata(wdata), .mem_wstrb(wstrb), .mem_rdata(from_device ? device : memory),
        .pcpi_wr(1'b0), .pcpi_rd(32'b0), .pcpi_wait(1'b0), .pcpi_ready(1'b0), .irq(32'b0));

    wire access = valid && !ready;
    wire is_device = address[28];
    riscv_memory store(.clk(clk), .enable(access && !is_device), .write(wstrb), .address(address[12:2]),
                       .data(wdata), .q(memory));

    // receiver
    reg [2:0] rxs = 3'b111;
    reg [15:0] rcnt = 0;
    reg [3:0] rbit = 0;
    reg rbusy = 0, received = 0;
    reg [7:0] rsh = 0, rbyte = 0;
    // transmitter
    reg [9:0] tsh = 10'h3FF;
    reg [15:0] tcnt = 0;
    reg [3:0] tbits = 0;
    reg [31:0] cycles = 0;
    initial led = 0;
    assign tx = tsh[0];
    always @(posedge clk) begin
        cycles <= cycles + 1;
        ready <= access;
        from_device <= is_device;
        // The LEDs blink all together when the processor stopped at an instruction it does not know.
        if (trap) led <= {4{cycles[23]}};

        if (tbits != 0) begin
            if (tcnt != 0) tcnt <= tcnt - 1;
            else begin tsh <= {1'b1, tsh[9:1]}; tbits <= tbits - 1; tcnt <= DIV - 1; end
        end
        if (access && is_device) begin
            case (address[3:2])
                0: begin
                    device <= {23'b0, received, rbyte};
                    if (wstrb[0]) begin tsh <= {1'b1, wdata[7:0], 1'b0}; tbits <= 10; tcnt <= DIV - 1; end
                    else received <= 0;
                end
                1: device <= {30'b0, tbits != 0, received};
                2: begin device <= led; if (wstrb[0]) led <= wdata[3:0]; end
                3: device <= cycles;
            endcase
        end

        rxs <= {rxs[1:0], rx};
        if (!rbusy) begin
            if (!rxs[2]) begin rbusy <= 1; rcnt <= DIV / 2; rbit <= 0; end
        end else if (rcnt != 0) rcnt <= rcnt - 1;
        else begin
            rcnt <= DIV - 1;
            rbit <= rbit + 1;
            if (rbit == 0) begin if (rxs[2]) rbusy <= 0; end
            else if (rbit == 9) begin rbusy <= 0; if (rxs[2]) begin rbyte <= rsh; received <= 1; end end
            else rsh <= {rxs[2], rsh[7:1]};
        end
    end
endmodule
