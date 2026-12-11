// Measures on a board the clocks of hdl/phase_clocks.v: the same PLL settings, and a second PLL
// whose clock samples them at a ratio that walks slowly through their periods (equivalent-time
// sampling). tools/phase_probe.py turns the samples into edge times, phase and duty cycle.
//
// A clock is not sampled directly: a flop toggles on each of its rising edges and another on
// each falling edge, so every edge of the clock is an edge of an ordinary data signal. The eight
// toggles are taken together on every sampling clock edge; every N-th sample goes out of the
// UART (8N1) as one byte, COUNT of them after configuration and then the line stays idle (the
// USB bridge of the Tang Nano 20K stops passing data after a while of a stream nobody reads),
// bit k = toggle k:
//   0 board clock rising, 1 o0 rising, 2 o90 rising, 3 od rising,
//   4 board clock falling, 5 o0 falling, 6 o90 falling, 7 od falling.
//
// Tang Nano 20K: sampling rPLL 27 MHz * 61 / 9 = 183 MHz, so the board clock toggle (13.5 MHz)
// advances 9/61 of its period per sample: 61 distinct phases.
// Basys 3: sampling MMCM 100 MHz * 61 / (6 * 8) = 127.08 MHz, 61 distinct phases of the 200 MHz toggles.
//
// With CAL defined the PLL has no phase shift and a 50 % duty cycle on every output and nothing
// else changes: the place and route stay the same, so what that build measures is the routing.
`ifdef CAL
`define PHASE90 0.0
`define DUTYD 0.5
`define PSDA "0000"
`else
`define PHASE90 90.0
`define DUTYD 0.25
`define PSDA "0100"
`endif
module phase_probe #(parameter DIV = 1589, parameter N = 64000, parameter COUNT = 40000) (input clk, output tx);
    wire o0, o90, od, s;
`ifdef XC7
    wire feedback, m0, m90, md, sfeedback, ms;
    PLLE2_BASE #(.CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT(8), .DIVCLK_DIVIDE(1),
                 .CLKOUT0_DIVIDE(4), .CLKOUT1_DIVIDE(4), .CLKOUT1_PHASE(`PHASE90),
                 .CLKOUT2_DIVIDE(32), .CLKOUT2_DUTY_CYCLE(`DUTYD)) pll (
        .CLKIN1(clk), .CLKFBIN(feedback), .CLKFBOUT(feedback), .RST(1'b0), .PWRDWN(1'b0),
        .CLKOUT0(m0), .CLKOUT1(m90), .CLKOUT2(md), .LOCKED());
    MMCME2_BASE #(.CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT_F(61.0), .DIVCLK_DIVIDE(6), .CLKOUT0_DIVIDE_F(8.0)) sampler (
        .CLKIN1(clk), .CLKFBIN(sfeedback), .CLKFBOUT(sfeedback), .RST(1'b0), .PWRDWN(1'b0),
        .CLKOUT0(ms), .LOCKED());
    BUFG b0 (.I(m0), .O(o0));
    BUFG b1 (.I(m90), .O(o90));
    BUFG b2 (.I(md), .O(od));
    BUFG b3 (.I(ms), .O(s));
`else
    rPLL #(.FCLKIN("27"), .IDIV_SEL(0), .FBDIV_SEL(1), .ODIV_SEL(16), .PSDA_SEL(`PSDA), .DUTYDA_SEL("1000"),
           .DYN_SDIV_SEL(4), .CLKOUTD_SRC("CLKOUT"), .DEVICE("GW2AR-18C")) pll (
        .CLKIN(clk), .CLKFB(1'b0), .RESET(1'b0), .RESET_P(1'b0), .FBDSEL(6'd0), .IDSEL(6'd0), .ODSEL(6'd0),
        .PSDA(4'd0), .FDLY(4'd0), .DUTYDA(4'd0), .CLKOUT(o0), .LOCK(), .CLKOUTP(o90), .CLKOUTD(od), .CLKOUTD3());
    rPLL #(.FCLKIN("27"), .IDIV_SEL(8), .FBDIV_SEL(60), .ODIV_SEL(4), .DEVICE("GW2AR-18C")) sampler (
        .CLKIN(clk), .CLKFB(1'b0), .RESET(1'b0), .RESET_P(1'b0), .FBDSEL(6'd0), .IDSEL(6'd0), .ODSEL(6'd0),
        .PSDA(4'd0), .FDLY(4'd0), .DUTYDA(4'd0), .CLKOUT(s), .LOCK(), .CLKOUTP(), .CLKOUTD(), .CLKOUTD3());
`endif
    reg ra = 0, r0 = 0, r90 = 0, rd = 0, fa = 0, f0 = 0, f90 = 0, fd = 0;
    always @(posedge clk) ra <= ~ra;
    always @(posedge o0) r0 <= ~r0;
    always @(posedge o90) r90 <= ~r90;
    always @(posedge od) rd <= ~rd;
    always @(negedge clk) fa <= ~fa;
    always @(negedge o0) f0 <= ~f0;
    always @(negedge o90) f90 <= ~f90;
    always @(negedge od) fd <= ~fd;

    reg [7:0] first = 0, second = 0;
    reg [9:0] frame = 10'h3ff;
    reg [15:0] n = 0, sent = 0;
    reg [11:0] baud = 0;
    always @(posedge s) begin
        first <= {fd, f90, f0, fa, rd, r90, r0, ra};
        second <= first;
        if (n == N - 1) begin
            n <= 0;
            baud <= 0;
            if (sent != COUNT) begin
                sent <= sent + 16'd1;
                frame <= {1'b1, second, 1'b0};
            end else
                frame <= 10'h3ff;
        end else begin
            n <= n + 16'd1;
            if (baud == DIV - 1) begin
                baud <= 0;
                frame <= {1'b1, frame[9:1]};
            end else
                baud <= baud + 12'd1;
        end
    end
    assign tx = frame[0];
endmodule
