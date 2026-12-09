module lut_probe(input wire [3:0] a, output wire led);
    LUT4 #(.INIT(16'h6996)) u_probe (
        .I0(a[0]), .I1(a[1]), .I2(a[2]), .I3(a[3]), .F(led)
    );
endmodule
