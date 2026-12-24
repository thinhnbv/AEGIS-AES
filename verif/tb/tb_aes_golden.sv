`timescale 1ns/1ps

// AES-128 examples from FIPS 197 (2001), Appendix B and Appendix C.1.
// Drive on the falling edge so all DUT state has settled before sampling.
module tb_aes_golden;
  logic clk = 0;
  logic reset_n = 0;
  logic init = 0;
  logic next = 0;
  logic [255:0] key = 0;
  logic [127:0] block = 0;
  wire ready, result_valid;
  wire [127:0] result;

  always #5 clk = ~clk;

  aes_core dut (
    .clk(clk), .reset_n(reset_n), .encdec(1'b1), .init(init),
    .next(next), .ready(ready), .key(key), .keylen(1'b0),
    .block(block), .result(result), .result_valid(result_valid)
  );

  task automatic check_example(input string path, input string label);
    integer fd;
    logic [127:0] aes_key, plaintext, expected;
    begin
      fd = $fopen(path, "r");
      if (!fd) $fatal(1, "Cannot open %s", path);
      if ($fscanf(fd, "%h %h %h", aes_key, plaintext, expected) != 3)
        $fatal(1, "Invalid vector in %s", path);
      $fclose(fd);
      if ((^{aes_key, plaintext, expected}) === 1'bx)
        $fatal(1, "Unknown bits in %s", path);

      // secworks takes the upper half of key for AES-128.
      @(negedge clk);
      if (ready !== 1'b1) $fatal(1, "Core not ready before %s", label);
      key = {aes_key, 128'b0};
      init = 1;
      @(negedge clk);
      init = 0;
      if (ready !== 1'b0) $fatal(1, "Key load not accepted");
      while (ready !== 1'b1) @(negedge clk);

      block = plaintext;
      next = 1;
      @(negedge clk);
      next = 0;
      if (ready !== 1'b0 || result_valid !== 1'b0)
        $fatal(1, "Block not accepted or stale result");
      while (result_valid !== 1'b1) @(negedge clk);
      if (result !== expected)
        $fatal(1, "Ciphertext mismatch for %s", label);
      $display("[PASS] FIPS 197 %s", label);
    end
  endtask

  initial begin
    repeat (3) @(negedge clk);
    reset_n = 1;
    check_example("verif/vectors/fips197_appb.txt", "Appendix B");
    check_example("verif/vectors/fips197_appc.txt", "Appendix C.1");
    $finish;
  end

  initial begin
    repeat (512) @(posedge clk);
    $fatal(1, "Timeout in golden AES handshake");
  end
endmodule
