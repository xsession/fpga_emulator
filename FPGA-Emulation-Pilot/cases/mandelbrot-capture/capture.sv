// Generated from the input bitstream and its routed connectivity.
module s6_capture(input wire clk, input wire [7:0] dio,
    input wire write_mode, compare0, compare1,
    output logic [7:0] address, output logic [3:0] state_bits, output wire capture_enable,
    output wire [3:0] next_state_bits);
    initial begin state_bits = 4'h3; address = 8'h00; end
    localparam logic [63:0] capture_a_init = 64'h3000300022002200;
    localparam logic [63:0] capture_b_init = 64'h00f0000000aa0000;
    localparam logic [63:0] capture_c_init = 64'h0000f0000000a0a0;
    localparam logic [63:0] capture_d_init = 64'h0000f0000000aa00;
    localparam logic [63:0] enable_a_init = 64'h000f05a0a00aa05a;
    localparam logic [63:0] next0_a_init = 64'hffa005a0ffaa05a0;
    localparam logic [63:0] next0_b_init = 64'h0dafcfcf0d0dcfcf;
    localparam logic [63:0] next0_c_init = 64'haaaafffff0e4e4e4;
    localparam logic [63:0] next1_d_init = 64'h8fc80fc0f2a6f2a6;
    wire next0_a_o6 = next0_a_init[{1'b1, state_bits[2], state_bits[1], state_bits[3], 1'b0, state_bits[0]}];
    wire next0_a_o5 = next0_a_init[{1'b0, state_bits[2], state_bits[1], state_bits[3], 1'b0, state_bits[0]}];
    wire next0_c_o5 = next0_c_init[{1'b0, compare1, compare0, next0_a_o5, next0_a_o6, write_mode}];
    wire next0_c_o6 = next0_c_init[{1'b1, compare1, compare0, next0_a_o5, next0_a_o6, write_mode}];
    wire next0_b_o6 = next0_b_init[{compare0, state_bits[0], next0_c_o6, state_bits[1], state_bits[3], state_bits[2]}];
    wire next1_d_o5 = next1_d_init[{1'b0, write_mode, state_bits[3], state_bits[1], state_bits[0], state_bits[2]}];
    wire next1_d_o6 = next1_d_init[{1'b1, write_mode, state_bits[3], state_bits[1], state_bits[0], state_bits[2]}];
    wire enable_a_o6 = enable_a_init[{1'b1, state_bits[2], state_bits[0], state_bits[1], 1'b0, state_bits[3]}];
    wire capture_a_o6 = capture_a_init[{1'b1, 1'b0, state_bits[3], dio[0], state_bits[2], dio[1]}];
    wire capture_a_o5 = capture_a_init[{1'b0, 1'b0, state_bits[3], dio[0], state_bits[2], dio[1]}];
    wire capture_b_o6 = capture_b_init[{1'b1, state_bits[3], state_bits[2], dio[2], 1'b0, dio[3]}];
    wire capture_b_o5 = capture_b_init[{1'b0, state_bits[3], state_bits[2], dio[2], 1'b0, dio[3]}];
    wire capture_c_o6 = capture_c_init[{1'b1, state_bits[2], dio[4], state_bits[3], 1'b0, dio[5]}];
    wire capture_c_o5 = capture_c_init[{1'b0, state_bits[2], dio[4], state_bits[3], 1'b0, dio[5]}];
    wire capture_d_o6 = capture_d_init[{1'b1, state_bits[2], state_bits[3], dio[6], 1'b0, dio[7]}];
    wire capture_d_o5 = capture_d_init[{1'b0, state_bits[2], state_bits[3], dio[6], 1'b0, dio[7]}];
    assign capture_enable = enable_a_o6;
    assign next_state_bits = {next1_d_o6, next1_d_o5, next0_b_o6, next0_c_o5};
    always @(posedge clk) begin
        state_bits <= next_state_bits;
        if (capture_enable) address <= {capture_d_o5, capture_d_o6, capture_c_o5, capture_c_o6, capture_b_o5, capture_b_o6, capture_a_o5, capture_a_o6};
    end
endmodule
