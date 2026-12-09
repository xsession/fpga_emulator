// Zero-delay digital resolution. A conflicting or floating lane has known=0.
// The separate overlap mask also detects same-level simultaneous drive.
module bidirectional_bus #(parameter int WIDTH = 8) (
    input wire [WIDTH-1:0] a_out, a_enable, a_known,
    input wire [WIDTH-1:0] b_out, b_enable, b_known,
    output wire [WIDTH-1:0] value, known, overlap, conflict
);
    assign overlap = a_enable & b_enable;
    assign conflict = overlap & a_known & b_known & (a_out ^ b_out);
    assign known = (a_enable | b_enable) & ~(a_enable & ~a_known)
                   & ~(b_enable & ~b_known) & ~conflict;
    assign value = ((a_out & a_enable) | (b_out & b_enable)) & known;
endmodule
