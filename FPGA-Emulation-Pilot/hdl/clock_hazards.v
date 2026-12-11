// A design that is only right when its clocks are: it answers over the UART whether a
// long path met its clock, and it holds the clock structures a timing check should name.
//
//   clk    the board clock: UART at 115200 baud (DIV = clock / baud)
//   fast   clk * (FBDIV + 1) / (IDIV + 1) from the PLL (PLL = 0: fast is clk); with XC7 defined
//          clk * FBDIV / (IDIV * ODIV) from a PLLE2
//          x changes every fourth edge. y is f(x) taken one edge after the change, so
//          that path has a single period. Three edges later y is compared with f(x),
//          which by then has had four periods. A difference counts as an error.
//   half   clk divided by a register: a clock made by logic
//
// Each byte received is answered with one byte. Bits 1:0 pick it: 0 and 1 the error count,
// 2 the low byte of the number of comparisons, 3 the divided-clock counter and the lock flag.
// Bit 4 asks the fast side for a new snapshot, which later bytes then read. The request
// goes through two registers; the snapshot stands still long before the next byte is in.
module clock_hazards #(parameter DIV = 234, parameter PLL = 1, parameter IDIV = 0, parameter FBDIV = 3,
                       parameter ODIV = 8) (
    input clk, input rx, output tx, output [3:0] led
`ifdef SIMULATION
    , input sim_fast      // the bench makes the PLL output, so that its edges fall exactly on those of clk
`endif
    );
    wire fast, lock;
    generate if (PLL) begin : synth
`ifdef SIMULATION
        reg [3:0] edges = 0;
        always @(posedge clk) if (!edges[3]) edges <= edges + 4'd1;
        assign fast = sim_fast;
        assign lock = edges[3];
`elsif XC7
        // 7-series: fast = clk * FBDIV / (IDIV * ODIV), the oscillator runs at clk * FBDIV / IDIV
        wire feedback, made;
        PLLE2_BASE #(.CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT(FBDIV), .DIVCLK_DIVIDE(IDIV), .CLKOUT0_DIVIDE(ODIV)) pll (
            .CLKIN1(clk), .CLKFBIN(feedback), .CLKFBOUT(feedback), .RST(1'b0), .PWRDWN(1'b0), .CLKOUT0(made), .LOCKED(lock));
        BUFG buffer (.I(made), .O(fast));
`else
        rPLL #(.FCLKIN("27"), .IDIV_SEL(IDIV), .FBDIV_SEL(FBDIV), .ODIV_SEL(ODIV), .DEVICE("GW2AR-18C")) pll (
            .CLKIN(clk), .CLKFB(1'b0), .RESET(1'b0), .RESET_P(1'b0), .FBDSEL(6'd0), .IDSEL(6'd0), .ODSEL(6'd0),
            .PSDA(4'd0), .FDLY(4'd0), .DUTYDA(4'd0), .CLKOUT(fast), .LOCK(lock), .CLKOUTP(), .CLKOUTD(), .CLKOUTD3());
`endif
    end else begin : plain
        assign fast = clk;
        assign lock = 1'b1;
    end endgenerate

    // fast side
    function [31:0] f(input [31:0] v);
        reg [31:0] a, b;
        begin
            a = v + {v[12:0], v[31:13]};
            b = (a ^ {a[6:0], a[31:7]}) + {v[20:0], v[31:21]};
            f = (b + {a[17:0], a[31:18]}) ^ {b[3:0], b[31:4]};
        end
    endfunction
    reg [31:0] x = 32'h1, y = 0;
    reg [1:0] step = 0;
    reg [15:0] errors = 0, checks = 0;
    reg [2:0] ask = 0;
    reg request = 0;
    reg [31:0] snapshot = 0;
    always @(posedge fast) begin
        step <= step + 1;
        if (step == 0) y <= f(x);
        if (step == 3) begin
            x <= {x[30:0], x[31] ^ x[21] ^ x[1] ^ x[0]};
            checks <= checks + 1;
            if (y != f(x) && errors != 16'hFFFF) errors <= errors + 1;
        end
        ask <= {ask[1:0], request};
        if (ask[2] != ask[1]) snapshot <= {checks, errors};
    end

    // a clock made by logic
    reg half = 0;
    reg [2:0] slow = 0;
    always @(posedge clk) half <= ~half;
    always @(posedge half) slow <= slow + 1;

    // receiver
    reg [2:0] rxs = 3'b111;
    reg [15:0] rcnt = 0;
    reg [3:0] rbit = 0;
    reg rbusy = 0;
    reg [7:0] rsh = 0, rbyte = 0;
    reg rstrobe = 0;
    always @(posedge clk) begin
        rxs <= {rxs[1:0], rx};
        rstrobe <= 0;
        if (!rbusy) begin
            if (!rxs[2]) begin rbusy <= 1; rcnt <= DIV / 2; rbit <= 0; end
        end else if (rcnt != 0) rcnt <= rcnt - 1;
        else begin
            rcnt <= DIV - 1;
            rbit <= rbit + 1;
            if (rbit == 0) begin if (rxs[2]) rbusy <= 0; end
            else if (rbit == 9) begin
                rbusy <= 0;
                if (rxs[2]) begin rbyte <= rsh; rstrobe <= 1; if (rsh[4]) request <= ~request; end
            end else rsh <= {rxs[2], rsh[7:1]};
        end
    end
    wire [7:0] reply = rbyte[1:0] == 0 ? snapshot[7:0] : rbyte[1:0] == 1 ? snapshot[15:8] :
                       rbyte[1:0] == 2 ? snapshot[23:16] : {lock, 4'd0, slow};
    assign led = {lock, 3'd0};
    // transmitter
    reg [9:0] tsh = 10'h3FF;
    reg [15:0] tcnt = 0;
    reg [3:0] tbits = 0;
    always @(posedge clk) begin
        if (tbits == 0) begin
            if (rstrobe) begin tsh <= {1'b1, reply, 1'b0}; tbits <= 10; tcnt <= DIV - 1; end
        end else if (tcnt != 0) tcnt <= tcnt - 1;
        else begin tsh <= {1'b1, tsh[9:1]}; tbits <= tbits - 1; tcnt <= DIV - 1; end
    end
    assign tx = tsh[0];
endmodule
