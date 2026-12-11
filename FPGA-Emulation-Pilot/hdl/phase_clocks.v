// Several clocks from one PLL, with a phase shift and an uneven duty cycle, for the
// multi-clock runtime and the phase-aware timing check.
//
//   o0    twice the board clock, phase 0          (Tang: CLKOUT 54 MHz; Basys 3: CLKOUT0 200 MHz)
//   o90   the same frequency, 90 degrees later     (CLKOUTP, PSDA_SEL 4; CLKOUT1_PHASE 90)
//   od    a slower clock                           (CLKOUTD = CLKOUT / 4; CLKOUT2 25 MHz, 25 % duty)
//   clk   the board clock itself, on its falling edge
//
// c0 counts o0. s90 takes c0 on each o90 edge: a crossing between related clocks whose launch and
// capture edges are only a quarter period apart. cd counts od, cn counts falling edges of clk.
// The 16 LEDs show the low four bits of each: {cn, cd, s90, c0}.
module phase_clocks(input clk, output [15:0] led);
    wire o0, o90, od;
`ifdef XC7
    wire feedback, m0, m90, md;
    PLLE2_BASE #(.CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT(8), .DIVCLK_DIVIDE(1),
                 .CLKOUT0_DIVIDE(4), .CLKOUT1_DIVIDE(4), .CLKOUT1_PHASE(90.0),
                 .CLKOUT2_DIVIDE(32), .CLKOUT2_DUTY_CYCLE(0.25)) pll (
        .CLKIN1(clk), .CLKFBIN(feedback), .CLKFBOUT(feedback), .RST(1'b0), .PWRDWN(1'b0),
        .CLKOUT0(m0), .CLKOUT1(m90), .CLKOUT2(md), .LOCKED());
    BUFG b0 (.I(m0), .O(o0));
    BUFG b1 (.I(m90), .O(o90));
    BUFG b2 (.I(md), .O(od));
`else
    rPLL #(.FCLKIN("27"), .IDIV_SEL(0), .FBDIV_SEL(1), .ODIV_SEL(16), .PSDA_SEL("0100"), .DUTYDA_SEL("1000"),
           .DYN_SDIV_SEL(4), .CLKOUTD_SRC("CLKOUT"), .DEVICE("GW2AR-18C")) pll (
        .CLKIN(clk), .CLKFB(1'b0), .RESET(1'b0), .RESET_P(1'b0), .FBDSEL(6'd0), .IDSEL(6'd0), .ODSEL(6'd0),
        .PSDA(4'd0), .FDLY(4'd0), .DUTYDA(4'd0), .CLKOUT(o0), .LOCK(), .CLKOUTP(o90), .CLKOUTD(od), .CLKOUTD3());
`endif
    reg [3:0] c0 = 0, s90 = 0, cd = 0, cn = 0;
    always @(posedge o0) c0 <= c0 + 4'd1;
    always @(posedge o90) s90 <= c0;
    always @(posedge od) cd <= cd + 4'd1;
    always @(negedge clk) cn <= cn + 4'd1;
    assign led = {cn, cd, s90, c0};
endmodule
