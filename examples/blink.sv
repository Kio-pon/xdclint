module blink #(
    parameter int LEDS = 8
) (
    input  logic            clk,
    input  logic            rst_n,
    input  logic [1:0]      btn,
    output logic [LEDS-1:0] led
);
    logic [26:0] count;

    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) count <= '0;
        else        count <= count + 27'(btn) + 27'd1;

    assign led = count[26 -: LEDS];
endmodule
