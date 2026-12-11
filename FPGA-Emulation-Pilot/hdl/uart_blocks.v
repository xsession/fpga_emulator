// UART self-test of the hard blocks: memories in five port shapes and three multipliers.
// Same protocol as uart_selftest.v: one digest byte back for every byte received.
// A reply is only sent after the memories have settled, so their latency does not matter.
module uart_blocks #(parameter DIV = 868) (
    input clk, input rx, output tx, output [3:0] led);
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
            else if (rbit == 9) begin rbusy <= 0; if (rxs[2]) begin rbyte <= rsh; rstrobe <= 1; end end
            else rsh <= {rxs[2], rsh[7:1]};
        end
    end
    // state and the blocks under test
    reg [31:0] s = 32'h12345678;
    reg [3:0] count = 0;
    reg [1:0] phase = 0;
    reg send = 0;
    wire we = phase == 2;
    integer i, j;

    reg [7:0] m8 [0:2047];            // 9-bit port shape
    reg [3:0] m4 [0:4095];
    reg m1 [0:16383];
    reg [15:0] mbe [0:1023];          // two byte enables
    reg [15:0] mrf [0:1023];          // one port, old word on a write
    reg [15:0] mwf [0:1023];          // one port, new word on a write
    reg [15:0] mreg [0:1023];         // extra output register
    reg [7:0] q8 = 0;
    reg [3:0] q4 = 0;
    reg q1 = 0;
    reg [15:0] qbe = 0, qrf = 0, qwf = 0, qreg = 0, qreg2 = 0;
    initial begin
        for (i = 0; i < 2048; i = i + 1) m8[i] = i * 8'h3B + 8'h11;
        // nested, because Yosys unrolls at most 4,000 turns of one loop
        for (i = 0; i < 16; i = i + 1) for (j = 0; j < 256; j = j + 1) m4[i * 256 + j] = (i * 256 + j) * 4'h7 + ((i * 256 + j) >> 5);
        for (i = 0; i < 64; i = i + 1) for (j = 0; j < 256; j = j + 1) m1[i * 256 + j] = ((i * 256 + j) * 16'h6A4D) >> 9;
        for (i = 0; i < 1024; i = i + 1) begin
            mbe[i] = i * 16'h1F35 + 16'h0101; mrf[i] = i * 16'h7A1B; mwf[i] = ~(i * 16'h0C3D); mreg[i] = i * 16'h4E21 ^ 16'hF00F;
        end
    end
    always @(posedge clk) begin
        q8 <= m8[s[10:0]];
        if (we) m8[s[26:16]] <= s[7:0] ^ rbyte;
        q4 <= m4[s[11:0]];
        if (we) m4[s[27:16]] <= s[3:0] ^ rbyte[7:4];
        q1 <= m1[s[13:0]];
        if (we) m1[s[29:16]] <= s[0] ^ rbyte[2];
        qbe <= mbe[s[9:0]];
        if (we && rbyte[0]) mbe[s[25:16]][7:0] <= s[7:0];
        if (we && rbyte[1]) mbe[s[25:16]][15:8] <= s[15:8];
        qrf <= mrf[s[9:0]];
        if (we) mrf[s[9:0]] <= s[31:16];
        if (we) begin mwf[s[9:0]] <= s[23:8]; qwf <= s[23:8]; end else qwf <= mwf[s[9:0]];
        qreg <= mreg[s[19:10]];
        qreg2 <= qreg;
        if (we) mreg[s[29:20]] <= s[15:0] ^ {rbyte, rbyte};
    end
    wire signed [31:0] ms = $signed(s[15:0]) * $signed({rbyte, s[23:16]});
    wire [17:0] m9 = s[8:0] * {1'b1, rbyte};
    wire [31:0] mu = s[31:16] * {8'hA5, rbyte};
    wire [31:0] next = ({s[30:0], s[31]} ^ ms ^ {mu[15:0], mu[31:16]} ^ {m9, q8, q4, q1, 1'b0} ^ {qbe, qrf} ^ {qwf, qreg2})
                       + 32'h9E3779B9;
    always @(posedge clk) begin
        send <= 0;
        case (phase)
            0: if (rstrobe) phase <= 1;
            1: phase <= 2;
            2: begin s <= next; count <= count + 1; phase <= 3; end
            3: begin send <= 1; phase <= 0; end
        endcase
    end
    assign led = count;
    // transmitter
    reg [9:0] tsh = 10'h3FF;
    reg [15:0] tcnt = 0;
    reg [3:0] tbits = 0;
    always @(posedge clk) begin
        if (tbits == 0) begin
            if (send) begin tsh <= {1'b1, s[31:24] ^ s[23:16] ^ s[15:8] ^ s[7:0], 1'b0}; tbits <= 10; tcnt <= DIV - 1; end
        end else if (tcnt != 0) tcnt <= tcnt - 1;
        else begin tsh <= {1'b1, tsh[9:1]}; tbits <= tbits - 1; tcnt <= DIV - 1; end
    end
    assign tx = tsh[0];
endmodule
