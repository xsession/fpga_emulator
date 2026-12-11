// Random Avalon-MM traffic against a10_hps_demo; prints every read so the RTL and the Arria 10 atom
// netlist can be compared line by line (tools/bus_case.py --check).
`timescale 1ns/1ps
module tb;
    reg clk = 0, reset = 1, read = 0, write = 0;
    reg [20:0] address = 0;
    reg [31:0] writedata = 0;
    reg [3:0] byteenable = 4'hF;
    wire [31:0] readdata, irq;
    wire waitrequest, readdatavalid;
    a10_hps_demo dut(.clk(clk), .reset(reset), .address(address), .read(read), .write(write),
        .writedata(writedata), .byteenable(byteenable), .readdata(readdata), .waitrequest(waitrequest),
        .readdatavalid(readdatavalid), .irq(irq));
    always #5 clk = ~clk;
    integer seed = 1, i, kind;
    reg [31:0] value;
    task cycle; begin @(posedge clk); #1; end endtask
    task wr(input [20:0] a, input [31:0] d, input [3:0] be); begin
        address = a; writedata = d; byteenable = be; write = 1; cycle; write = 0; end endtask
    task rd(input [20:0] a); begin
        address = a; byteenable = 4'hF; read = 1; cycle; read = 0;
        while (!readdatavalid) cycle;
        $display("R %06x %08x irq %08x", a, readdata, irq); cycle; end endtask
    initial begin
        repeat (4) cycle; reset = 0; cycle;
        rd(21'h0);
        wr(21'h24, 1, 4'hF);
        for (i = 0; i < 32; i = i + 1) wr(21'h100 + 4 * i, i * 7, 4'h1);
        for (i = 0; i < 4000; i = i + 1) begin
            kind = $unsigned($random(seed)) % 10;
            value = $random(seed);
            case (kind)
                0: wr(21'h04, value, $unsigned($random(seed)) % 16);
                1: wr(21'h08 + 4 * ($unsigned($random(seed)) % 2), value, 4'hF);
                2: wr(21'h1000 + 4 * ($unsigned($random(seed)) % 1024), value, $unsigned($random(seed)) % 16);
                3: rd(21'h1000 + 4 * ($unsigned($random(seed)) % 1024));
                4: wr(21'h100 + 4 * ($unsigned($random(seed)) % 32), value, 4'h1);
                5: rd(21'h2C);
                6: rd(4 * ($unsigned($random(seed)) % 12));
                7: wr(21'h1C, $unsigned($random(seed)) % 64, 4'hF);
                8: wr(21'h20, 1, 4'hF);
                9: begin rd(21'h10); rd(21'h14); end
            endcase
        end
        $finish;
    end
endmodule
