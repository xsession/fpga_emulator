module feature_probe(input wire clk, d, control, ce, output wire q);
    DFFRE u_probe(.CLK(clk), .D(d), .RESET(control), .CE(ce), .Q(q));
endmodule
