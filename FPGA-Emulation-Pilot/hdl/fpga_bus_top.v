// Bus ABI 1 top (runtime/bus_model.cpp) around a10_hps_demo, the RTL or its Arria 10 atom netlist.
module fpga_bus_top(
    input clk, input reset, input [20:0] address, input read, input write,
    input [31:0] writedata, input [3:0] byteenable,
    output [31:0] readdata, output waitrequest, output readdatavalid, output [31:0] irq
);
    a10_hps_demo fabric(.clk(clk), .reset(reset), .address(address), .read(read), .write(write),
        .writedata(writedata), .byteenable(byteenable), .readdata(readdata), .waitrequest(waitrequest),
        .readdatavalid(readdatavalid), .irq(irq));
endmodule
