`default_nettype none

// Functional I/O of aegis_aes_top, without the monitors or status pins.
// Register requests and issue one-cycle init/next pulses to vanilla secworks.
module aes128_golden_top (
    input  wire         clk,
    input  wire         rst_n,
    input  wire [127:0] key,
    input  wire         key_valid,
    input  wire [127:0] data_in,
    input  wire         data_in_valid,
    output wire [127:0] data_out,
    output reg          data_out_valid,
    output wire         busy
);
  localparam [2:0] EMPTY = 0, KEY_START = 1, KEY_WAIT = 2, READY = 3,
                   BLOCK_START = 4, BLOCK_WAIT = 5;
  reg [2:0] state;
  reg [127:0] key_reg, block_reg;
  wire core_ready, core_valid;
  wire [127:0] result;

  aes_core u_core (
      .clk(clk), .reset_n(rst_n), .encdec(1'b1), .keylen(1'b0),
      .key({key_reg, 128'b0}), .block(block_reg),
      .init(state == KEY_START), .next(state == BLOCK_START),
      .ready(core_ready), .result_valid(core_valid), .result(result)
  );

  assign busy = (state != EMPTY) && (state != READY);
  assign data_out = data_out_valid ? result : 128'b0;

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      state <= EMPTY;
      key_reg <= 0;
      block_reg <= 0;
      data_out_valid <= 0;
    end else begin
      data_out_valid <= 0;
      case (state)
        EMPTY, READY: begin
          if (key_valid) begin
            key_reg <= key;
            state <= KEY_START;
          end else if ((state == READY) && data_in_valid) begin
            block_reg <= data_in;
            state <= BLOCK_START;
          end
        end
        // The core samples init/next on this edge, then clears ready/valid.
        KEY_START: state <= KEY_WAIT;
        KEY_WAIT: if (core_ready) state <= READY;
        BLOCK_START: state <= BLOCK_WAIT;
        BLOCK_WAIT: if (core_valid) begin
          data_out_valid <= 1;
          state <= READY;
        end
        default: state <= EMPTY;
      endcase
    end
  end
endmodule

`default_nettype wire
