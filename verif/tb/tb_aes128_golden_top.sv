`timescale 1ns/1ps

// Run unchanged on RTL and the logic synthesized by Yosys. Only use the pins.
module tb_aes128_golden_top;
  logic clk = 0, rst_n = 0, key_valid = 0, data_in_valid = 0;
  logic [127:0] key = 0, data_in = 0;
  wire [127:0] data_out;
  wire data_out_valid, busy;
  integer checked = 0;
  always #5 clk = ~clk;
  aes128_golden_top dut (.*);

  task automatic no_result;
    if (data_out_valid !== 0 || data_out !== 0)
      $fatal(1, "Stray output after %0d blocks", checked);
  endtask

  task automatic load_key(input [127:0] k);
    begin
      key = k;
      key_valid = 1;
      data_in_valid = 1;  // key has priority
      @(negedge clk);
      key_valid = 0;
      data_in_valid = 0;
      key = 0;
      if (busy !== 1) $fatal(1, "Key not accepted");
      while (busy !== 0) begin
        no_result();
        @(negedge clk);
      end
      no_result();
    end
  endtask

  task automatic encrypt(input [127:0] pt, input [127:0] expected);
    begin
      data_in = pt;
      data_in_valid = 1;
      @(negedge clk);
      data_in_valid = 0;
      data_in = 0;
      if (busy !== 1) $fatal(1, "Block not accepted");
      // An extra request during encryption must not affect this transaction.
      key_valid = 1;
      data_in_valid = 1;
      no_result();
      @(negedge clk);
      key_valid = 0;
      data_in_valid = 0;
      while (busy !== 0) begin
        no_result();
        @(negedge clk);
      end
      if (data_out_valid !== 1 || data_out !== expected)
        $fatal(1, "Bad or missing output for block %0d", checked + 1);
      checked = checked + 1;
    end
  endtask

  task automatic check_file(input string path, input integer count);
    integer fd, i;
    reg [127:0] k, pt, ct, previous_key;
    begin
      fd = $fopen(path, "r");
      if (!fd) $fatal(1, "Cannot open %s", path);
      for (i = 0; i < count; i = i + 1) begin
        if ($fscanf(fd, "%h %h %h", k, pt, ct) != 3)
          $fatal(1, "Missing vector %0d in %s", i, path);
        if ((^{k,pt,ct}) === 1'bx) $fatal(1, "Unknown vector bits");
        if (i == 0 || k != previous_key) load_key(k);
        encrypt(pt, ct);
        previous_key = k;
      end
      $fclose(fd);
      @(negedge clk);
      no_result();
    end
  endtask

  initial begin
    repeat (3) @(negedge clk);
    rst_n = 1;
    data_in_valid = 1;
    @(negedge clk);
    data_in_valid = 0;
    if (busy !== 0) $fatal(1, "Accepted block before key");
    no_result();

    load_key(128'h1);
    data_in_valid = 1;
    repeat (4) @(negedge clk);
    data_in_valid = 0;
    rst_n = 0;
    @(negedge clk);
    if (busy !== 0) $fatal(1, "Reset did not abort operation");
    no_result();
    rst_n = 1;

    check_file("verif/vectors/fips197_appb.txt", 1);
    check_file("verif/vectors/fips197_appc.txt", 1);
    check_file("verif/vectors/nist_kat.txt", 16);
    check_file("verif/vectors/nist_mct.txt", 32);
    if (checked != 50) $fatal(1, "Incomplete run");
    $display("[PASS] AES-128 baseline: %0d external results", checked);
    $finish;
  end

  initial begin
    repeat (10000) @(posedge clk);
    $fatal(1, "Timeout after %0d blocks", checked);
  end
endmodule
