// UART self-test for a real board and its emulated image.
// Every received byte is folded into a 32-bit state through a memory (block RAM
// at AW = 10, LUT RAM when small), a LUT RAM, a 16 x 16 multiplier and an adder.
// One digest byte comes back per byte, so a wrong cell shows in every later reply.
// 115200 baud, 8N1: DIV is the clock divided by the baud rate.
module uart_selftest #(parameter DIV = 868, parameter AW = 10) (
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
    // state
    reg [31:0] s = 32'h12345678;
    reg [15:0] bram [0:(1<<AW)-1];
    reg [7:0] lram [0:15];
    reg [15:0] bq = 0;
    reg [3:0] count = 0;
    reg [1:0] phase = 0;
    reg send = 0;
    integer i;
    initial begin
        for (i = 0; i < (1<<AW); i = i + 1) bram[i] = (i * 16'h9E37) ^ 16'h5A5A;
        for (i = 0; i < 16; i = i + 1) lram[i] = i * 8'h1D + 8'h03;
    end
    wire [7:0] lq = lram[s[13:10]];
    wire [31:0] m = s[15:0] * {8'hA5, rbyte};
    wire [31:0] next = ({s[30:0], s[31]} ^ m ^ {bq, lq, rbyte}) + 32'h9E3779B9;
    always @(posedge clk) begin
        send <= 0;
        bq <= bram[s[AW-1:0]];
        if (phase == 2) bram[s[AW+15:16]] <= s[15:0] ^ {rbyte, rbyte};
        if (phase == 2) lram[rbyte[3:0]] <= s[31:24];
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
