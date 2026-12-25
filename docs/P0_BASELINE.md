# P0 · Tái lập kết quả cơ sở của AEGIS-AES

P0 xác nhận phiên bản golden, đường chọn nguồn và khả năng báo lỗi của testbench.
Dùng một checkout riêng nếu đang có thay đổi local. Từ thư mục gốc, chạy

```bash
make doctor
make p0
```

## Môi trường

Cần Git, GNU Make, Bash, Python 3.10+ với PyYAML và Icarus Verilog
(`iverilog`, `vvp`). Dùng terminal có đủ các lệnh này trên PATH.
GitHub Actions chạy trên Ubuntu 24.04. Có thể cài các phụ thuộc trên Ubuntu bằng

```bash
sudo apt-get update
sudo apt-get install git make bash python3 python3-yaml iverilog verilator yosys
```

`make doctor` in phiên bản các công cụ bắt buộc và đường dẫn công cụ tùy chọn.
Giá trị null nghĩa là chưa tìm thấy lệnh trên PATH của tiến trình hiện tại.
Kết quả trên runner không phản ánh license hay phần mềm trên máy cá nhân.
Windows cần môi trường hỗ trợ các lệnh trên. Tên `CLEAN` và `clean` cùng
trỏ tới một file `trigger_clean.txt` để tránh xung đột khi checkout.

## Những gì make p0 chạy

| Phép kiểm | Cách đọc kết quả |
| --- | --- |
| Snapshot | So khớp Git blob ID của 7 RTL, 5 TB và LICENSE với [secworks/aes tại 80dc471](https://github.com/secworks/aes/tree/80dc4718e1dcbbdb4b0dd1bdb393d8f7b98981dc). |
| Golden upstream | Chạy riêng từng TB gốc với top tường minh và giới hạn thời gian. Kiểm tra cả dòng tổng kết vì TB upstream có thể gọi `$finish` sau lỗi. |
| Golden của đội | Chạy hai ví dụ AES-128 của FIPS 197 (2001) Appendix B và C.1, dùng hai khóa liên tiếp và có watchdog. |
| Chọn nguồn | Với từng thư mục case, so lệnh `make -n regress` của tên đầy đủ và ID ngắn trên Icarus và Verilator. Kiểm tra source tapped và simulator được chọn. Đây là kiểm tra lệnh build. |
| Đối chứng âm | Tên case không tồn tại, kết quả C.1 sai một bit và bản sao LICENSE bị thay đổi đều phải trả mã lỗi đúng lý do. Hai phép thử sửa file chỉ chạy trong thư mục tạm. |
| Clean | Chạy security TB trên clean để kiểm tra đầu ra ngoài. Chạy riêng 16 dòng KAT và 100 dòng giả ngẫu nhiên đã lưu qua regression. |
| T01 | Chạy security TB với `CASE=T01`. Kiểm tra tên đầy đủ từ chính dòng kết quả của testbench. |

Lệnh kết thúc thành công khi mọi phép kiểm trên đạt. Ba đối chứng âm có
mã thoát con khác 0 đúng dự kiến. Một lần chạy bị dừng giữa chừng không
được xem là kết quả đạt. Đối chiếu thời điểm bắt đầu và SHA của báo cáo.

## Chạy riêng và xử lý lỗi

```bash
make golden-check
make golden-upstream
make golden-vectors
make security CASE=clean
make regress CASE=clean SIM=iverilog MCT_LIMIT=100
make security CASE=T01
```

- `make golden` gộp kiểm tra snapshot và cả hai nhóm test golden.
- Bình thường không cần kết nối mạng để chạy các test. Khi thiếu file upstream,
  `bash scripts/fetch_golden.sh` lấy đúng commit đã khóa và chỉ tạo file bị thiếu.
  Khi hash khác, kiểm tra diff và LF. Script không tự ghi đè nội dung local.
- `make gen-cfg` sinh lại CFG từ YAML. Lệnh từ chối tên case sai và checker lạ.
  `make check-vectors` kiểm tra các vector bắt buộc cùng alias đang có.
- `make sim` chạy core raw bằng Icarus. T01 dùng TB riêng của dự án.
  Các case còn lại chạy hai ví dụ AES. Để kiểm tra wrapper, dùng `make security`.
- Xem `build/golden/<top>.log` khi lỗi biên dịch, timeout hoặc thiếu tổng kết.
  Xem `build/p0/<step>.log` để biết lệnh, source và thông báo của từng phép thử.

## Lưu bằng chứng

`build/p0/manifest.json` ghi SHA checkout, trạng thái dirty trước khi chạy,
hash SHA-256 của đầu vào, các file tapped, CFG sau khi chạy thành công,
phiên bản công cụ, lệnh, thời gian, exit code và đường dẫn log.
Các lần chạy dùng lại thư mục build. Sao lưu bằng chứng cần giữ trước lần chạy tiếp.
Thư mục build được loại khỏi Git.

[Workflow P0](../.github/workflows/p0.yml) chạy thêm các phép kiểm trên runner.

- Verilator chạy `make regress CASE=clean SIM=verilator MCT_LIMIT=0` và
  kiểm tra đủ 10.016 dòng khớp, không ghi nhận alarm trong regression.
- Yosys đọc RTL, dựng hierarchy cho `aes_core`, hạ các process và chạy `check -assert`.
- Dựng lại CFG không được làm thay đổi file tracked hay để lại CFG ngoài danh sách.
- Tải gói `p0-evidence` ở trang Actions của đúng commit trong vòng 14 ngày.
  Gói này chứa log golden, manifest P0, log từng bước và regression Verilator.
  Kết quả Verilator và Yosys được chấm riêng sau bước `make p0`.

## Giới hạn và việc tiếp theo

16 dòng KAT có một dòng lặp. 10.000 dòng còn lại do dự án sinh với seed cố định.
Số dòng chạy không phải số ví dụ FIPS độc lập. TB regression hiện chấm chủ yếu
trên tín hiệu trong core. Ở P1 cần scoreboard tại cổng ngoài cho từng giao dịch
để kiểm cả valid thiếu, trễ hoặc lặp. T01 là phép thử đối chứng đã có.
Mỗi case còn lại cần được chấm độc lập trước khi đưa vào kết quả nghiên cứu.

P0 chưa xác nhận formal, UVM, coverage, timing hay layout. CI chạy riêng
`make test-baseline` cho 50 kết quả mã hóa trên RTL của wrapper golden và
50 kết quả với netlist generic do Yosys tạo. CI cũng dùng Icarus và báo cáo
Genus giả lập để kiểm tra luồng lưu evidence, phát hiện netlist bị thay đổi
và xác minh checksum sau khi xóa build tạm. Gói `p0-evidence` trên GitHub
chỉ chứa kết quả CI. Xem [hướng dẫn chạy tại lab](../backend/cadence/README.md)
để tạo gói riêng cho Genus và GLS của netlist đã map. Lưu kết quả của từng công cụ,
thư viện và corner riêng. Không dùng kết quả CI để kết luận về timing
hay diện tích ASIC.
