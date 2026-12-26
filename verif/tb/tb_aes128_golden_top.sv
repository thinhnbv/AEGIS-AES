`timescale 1ns/1ps

// Pin-only scoreboard for Golden and AEGIS Clean, on RTL or mapped netlists.
module tb_aes128_golden_top;
  logic clk = 0, rst_n = 0, key_valid = 0, data_in_valid = 0;
  logic [127:0] key = 0, data_in = 0;
  wire [127:0] data_out;
  wire data_out_valid, busy;
  integer checked = 0;
  integer cycles = 0;
  always #5 clk = ~clk;
  always @(posedge clk) cycles = cycles + 1;

`ifdef AEGIS_CLEAN
  wire sec_alarm, sec_warning;
  wire [7:0] sec_status;
  logic red_probe = 0;
  aegis_aes_top dut (.*);

  // Sample settled pins, including idle and rekey cycles. The directed
  // zero block before reset exercises RED separately from the 50 results.
  always @(negedge clk) begin
    if (sec_alarm !== 0)
      $fatal(1, "Unexpected alarm at cycle %0d", cycles);
    if ({sec_warning, sec_status} !== 9'd0 &&
        !(red_probe && {sec_warning, sec_status} === {1'b1, 8'h08}))
      $fatal(1, "Unexpected security pins at cycle %0d warning=%b status=%h",
             cycles, sec_warning, sec_status);
  end
`else
  aes128_golden_top dut (.*);
`endif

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
    integer accepted;
    begin
      data_in = pt;
      data_in_valid = 1;
      @(negedge clk);
      data_in_valid = 0;
      data_in = 0;
      accepted = cycles; // rising edge accepting this input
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
      $display("[LATENCY] block=%0d cycles=%0d", checked, cycles - accepted);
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
`ifdef AEGIS_CLEAN
    red_probe = 1;
`endif
    repeat (4) begin
      @(negedge clk);
      no_result();
    end
`ifdef AEGIS_CLEAN
    if ({sec_warning, sec_status} !== {1'b1, 8'h08})
      $fatal(1, "Missing RED-only warning before reset");
`endif
    data_in_valid = 0;
    rst_n = 0;
    @(negedge clk);
    if (busy !== 0) $fatal(1, "Reset did not abort operation");
`ifdef AEGIS_CLEAN
    red_probe = 0;
    if ({sec_alarm, sec_warning, sec_status} !== 10'd0)
      $fatal(1, "Reset did not clear security outputs");
`endif
    no_result();
    rst_n = 1;

    check_file("verif/vectors/fips197_appb.txt", 1);
    check_file("verif/vectors/fips197_appc.txt", 1);
    check_file("verif/vectors/nist_kat.txt", 16);
    check_file("verif/vectors/nist_mct.txt", 32);
    if (checked != 50) $fatal(1, "Incomplete run");
    repeat (5) begin
      @(negedge clk);
      no_result();
    end
`ifdef AEGIS_CLEAN
    $display("[PASS] AEGIS clean: %0d external results, RED reset OK, security pins quiet", checked);
`else
    $display("[PASS] AES-128 baseline: %0d external results", checked);
`endif
    $finish;
  end

  initial begin
    repeat (10000) @(posedge clk);
    $fatal(1, "Timeout after %0d blocks", checked);
  end
endmodule
