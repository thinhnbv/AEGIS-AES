# Tổng hợp AES-128 Golden và AEGIS-AES Clean

**Bước 6 của roadmap ASIC** nằm ở [phần AEGIS-AES Clean](#clean).
**Bước 7–9 của roadmap ASIC** nằm ở [phần GLS và so sánh](#compare).
**Bước 10** đo [chi phí diện tích của từng monitor](#ablation).
**Bước 11** [tổng hợp Golden và Clean tại ba corner](#multicorner).
Các mục 1–8 đầu trang hướng dẫn riêng cho Golden.

Nếu đã tổng hợp thành công, chuyển thẳng đến [bước 6](#gls).
Để chạy lại từ đầu sau khi kiểm tra môi trường ở bước 2, dùng `make asic-golden`
rồi xác minh gói ở [bước 7](#evidence).

Mục tiêu của lần chạy đầu là tạo netlist đã map, kiểm tra ràng buộc và
xác định nguồn dữ liệu diện tích. Giữ riêng kết quả từng lần chạy trong
`build/cadence/genus/golden/`. Các file công nghệ và license ở lại máy lab.

## 1. Chuẩn bị bản làm việc trên SSH

Đăng nhập bằng tài khoản đã chạy thành công bài thử Genus. Tạo một checkout
riêng để giữ nguyên các thư mục đang làm việc.

```bash
cd /home/thinh_work &&
git clone --single-branch --branch verif/repro-baseline \
  https://github.com/thinhnbv/AEGIS-AES.git AEGIS-AES-genus &&
cd AEGIS-AES-genus &&
git log -1 --oneline
```

Nếu đã clone vào thư mục này, kiểm tra `git remote -v` và `git status -sb`
trong đó. Khi đúng repo, đúng nhánh và không có sửa đổi cục bộ, cập nhật
bằng `git pull --ff-only origin verif/repro-baseline`.

Máy lab không cần Internet sau khi có mã nguồn. Nếu không thể clone ở lab,
chạy `git archive --format=tar.gz -o AEGIS-AES-genus.tar.gz origin/verif/repro-baseline`
từ repo đã chạy `git fetch origin` trên máy cá nhân. Chuyển gói sang
`/home/thinh_work` bằng SCP hoặc SFTP. Trong thư mục đó, dùng
`mkdir AEGIS-AES-genus && tar -xzf AEGIS-AES-genus.tar.gz -C AEGIS-AES-genus`.
Ghi lại SHA bằng `git rev-parse origin/verif/repro-baseline` trên máy cá nhân.
Bản archive thiếu thông tin Git nên trường `git_commit` có thể trống.

## 2. Kiểm tra môi trường

```bash
cd /home/thinh_work/AEGIS-AES-genus
command -v genus
python3 --version
make --version | head -n 1
export GPDK="$HOME/cadence/installs/DDI251/INNOVUS251/share/FoundationFlows/EXAMPLES/INNOVUS/DESIGN/GPDK/LIBS/GPDK045"
make genus-check
```

Dùng Python từ 3.9 trở lên. Nếu cần chọn bản khác, thêm
`PYTHON=python3.9` vào cả hai lệnh make. Không cần cài PyYAML, Yosys hay
simulator để chạy Genus. Nếu thiếu make, dùng `python3 scripts/genus_golden.py --check`
và `python3 scripts/genus_golden.py` cho hai bước tương ứng.

Kiểm tra đường dẫn Genus, 13 file secworks đúng bản, 7 file đầu vào, metadata
của `timing/typical.lib` và kích thước MACRO trong `gsclib045.lef`.
`PREFLIGHT OK` xác nhận kiểm tra đầu vào. Bước này chưa gọi Genus hay mượn license.
Nếu có cảnh báo thiếu `area` dương trong Liberty, vẫn có thể chạy để kiểm tra mapping.

## 3. Tổng hợp ở corner typical

```bash
make genus-golden CORNER=typical PERIOD_NS=10
```

Script in `RUN_DIR=...` trước khi chạy Genus ở batch mode. Có thể mở thêm
một phiên SSH để theo dõi bằng các lệnh sau. Dùng Ctrl+C để thoát tail.

```bash
cd /home/thinh_work/AEGIS-AES-genus
RUN_DIR=$(cat build/cadence/genus/golden/last_run.txt)
tail -f "$RUN_DIR/synthesis.log"
```

Mỗi lần chạy có thư mục mới. `last_run.txt` trỏ tới lần bắt đầu gần nhất,
kể cả khi gặp lỗi. Khi chạy song song, dùng đúng đường dẫn `RUN_DIR` mà
lệnh của bạn đã in. Sao lưu kết quả cần giữ trước khi dùng `make clean`.

## 4. Đọc kết quả

```bash
RUN_DIR=$(cat build/cadence/genus/golden/last_run.txt)
cat "$RUN_DIR/summary.json"
head -n 24 "$RUN_DIR/area.rpt"
head -n 30 "$RUN_DIR/gates.rpt"
head -n 50 "$RUN_DIR/timing.rpt"
head -n 55 "$RUN_DIR/qor.rpt"
grep -E 'create_clock|set_(input|output)_delay' "$RUN_DIR/aes128_golden_top.sdc" | head -n 12
```

| Dấu hiệu | Cách xử lý |
| --- | --- |
| `status=RUN_COMPLETE` | Genus trả mã 0, có marker cuối, đủ báo cáo, đúng tên module và có clock trong SDC xuất ra. Xem thêm warning, cell chưa map, timing và diện tích. |
| `status=FAILED` | Đọc `error` trong JSON và `tail -n 80 "$RUN_DIR/synthesis.log"`. Xử lý lỗi đầu tiên của Genus rồi chạy lại. |
| `area_status=REPORTED` | Tổng ở bảng đầu `gates.rpt` dương. Đối chiếu với `Area mode`, đơn vị và tổng cell trong `area.rpt`. |
| `REVIEW_ZERO` hoặc `REVIEW_FORMAT` | Diện tích bằng 0 hoặc parser không đọc được bảng. Không dùng số đó làm mẫu số tính overhead. |
| `lef_footprint_um2` | Tổng số lượng từng loại cell nhân với chiều rộng và chiều cao MACRO từ LEF. Chỉ tính khi khớp mọi tên và tổng số cell. Giá trị này chưa gồm khoảng trống, routing hay diện tích core sau place & route. |
| `REVIEW_SLACK` hoặc `REVIEW_NO_SLACK` | Kiểm tra path, đơn vị, clock period, slack, WNS/TNS và endpoint chưa ràng buộc. Marker hoàn tất không chứng minh timing đạt. |

Netlist là `aes128_golden_top.v`. Giữ kèm `aes128_golden_top.sdc`, `input.sdc`,
`sources.list`, bốn báo cáo, log và JSON chứa SHA của đầu vào. Giữ log gốc
trong lab vì có thể chứa đường dẫn license. Khi chia sẻ lỗi chỉ trích các dòng
liên quan và bỏ thông tin nội bộ.

## 5. Phạm vi phép đo và các lần chạy bổ sung

[Wrapper](../../rtl/baseline/aes128_golden_top.v) dùng `aes_core` secworks
nguyên bản và cố định AES-128 encryption. [Filelist](golden.f) có sáu nguồn
secworks để resolve hierarchy và một wrapper. Không có bus wrapper, testbench,
monitor hoặc logic phản ứng của AEGIS. Kết quả bao gồm thanh ghi key/block và
FSM giao tiếp. Khi so sánh overhead, giữ cùng giao diện chức năng, thư viện,
corner, constraints, cách đo diện tích và flow cho cả hai bản.

[SDC](golden.sdc.in) giả định một clock lý tưởng 10 ns (100 MHz), delay I/O
tối đa 20% chu kỳ (2 ns mặc định), tối thiểu 0. Loại `rst_n` bất đồng bộ bằng
false path. Chưa kiểm tra recovery/removal, tải ngoài, clock tree hay ký sinh
sau routing. Chưa thể kết luận Fmax hoặc signoff từ lần chạy này.

```bash
# Mỗi lệnh tổng hợp lại độc lập, không phải MMMC trên một netlist.
make genus-golden CORNER=slow PERIOD_NS=10
make genus-golden CORNER=fast PERIOD_NS=10

# Chỉ chẩn đoán khi cần cô lập lỗi đọc LEF hoặc so với bài thử Liberty-only.
make genus-golden NO_LEF=1
```

Để kiểm tra wrapper riêng trên máy có Icarus và Yosys, chạy `make test-baseline`.
Testbench so 50 kết quả qua cổng ngoài trên RTL và trên netlist generic
sau tối ưu logic. CI dùng Tcl giả lập cho phần điều khiển Genus. Việc kiểm
tra netlist đã map với model cell GPDK045 vẫn là bước riêng tại lab.

<a id="gls"></a>

## 6. Chạy functional GLS trên netlist đã có

Tại thư mục gốc repo, kiểm tra `iverilog` và `vvp`. Model mặc định là
`$HOME/cadence/installs/DDI251/JSTUDIO251/share/studio/RAK/Joules_RTL_Power/RAK/Basic_Features/DATA/libraries/verilog/typical.v`.
Để dùng model khác, truyền `CELL_MODEL=/path/to/model.v` khi chạy GLS.
`CORNER` chỉ chọn Liberty cho Genus. Luôn kiểm tra model tương ứng khi đổi bộ thư viện.

```bash
cd /home/thinh_work/AEGIS-AES-genus
command -v iverilog vvp
RUN=$(cat build/cadence/genus/golden/last_run.txt)
echo "$RUN"
cat "$RUN/summary.json"
make gls-golden RUN_DIR="$RUN"
```

Chọn đúng `RUN_DIR` nếu cần lưu một lần cũ. Lệnh này dùng netlist có sẵn,
testbench của repo và 4 file vector. Icarus chạy với `-g2012 -gno-specify -Ttyp`,
không annotate SDF. Mỗi lần ghi vào một thư mục mới trong `build/gls/`.
Kiểm tra `GLS_DIR` đã in, `compile.log`, `simulation.log` và `gls.json`.
Hai lệnh compile và simulation phải trả mã 0, log mô phỏng phải có đúng
một dòng `[PASS] AES-128 baseline: 50 external results` và không có lỗi
`ERROR:` hoặc `FATAL:`. Đây là 50 kết quả chức năng tại cổng ngoài.
Chưa kiểm tra tương đương hình thức hoặc timing sau layout.

<a id="evidence"></a>

## 7. Lưu và xác minh evidence

```bash
GLS=$(cat build/gls/last_run.txt)
make report-golden GLS_DIR="$GLS"
```

Nếu đã chạy Icarus thủ công từ trước và muốn lưu thêm hai log gốc,
thêm `ORIGINAL_GLS=build/gls/<thư-mục-cũ>` vào lệnh report. Script sao chép
`compile.log` và `simulation.log` cũ vào `manual_unverified/`. Các log cũ
không chứng minh được netlist nào đã chạy. Chỉ lần GLS mới có hash được
dùng để tính kết quả. Với đầu ra Genus trước khi có `outputs_sha256`,
`netlist_hashed_at=gls` cho biết lần đầu ghi hash là lúc chạy lại GLS.

Lệnh report đọc đường dẫn Genus trong `gls.json` và kiểm tra lại các hash.
Nó tạo một thư mục riêng có quyền 0700 tại `../AEGIS-AES-evidence/golden/`.
Khi chạy nối tiếp, dùng các lệnh dưới đây **sau khi report thành công**.
Khi chạy song song, dùng trực tiếp `EVIDENCE_DIR` in ra từ đúng lần chạy.
Các file `last_run.txt` chỉ phục vụ chọn nhanh.

```bash
EVIDENCE=$(cat ../AEGIS-AES-evidence/golden/last_run.txt)
echo "$EVIDENCE"
(cd "$EVIDENCE" && sha256sum -c SHA256SUMS && cat metrics.json)
```

| File hoặc thư mục | Nội dung |
| --- | --- |
| `metrics.json`, `metrics.csv` | Một lần đo với commit Genus và GLS riêng, corner, clock, cell count, diện tích, setup slack, TNS, số path vi phạm và kết quả 50 giao dịch. |
| `genus/` | Summary gốc, log, netlist, SDC, filelist và 4 báo cáo. |
| `gls/` | Hai log Icarus và manifest chứa lệnh, phiên bản, SHA-256 của model, netlist, testbench và vector. |
| `SHA256SUMS` | Checksum của từng file trong gói để kiểm tra sau khi sao lưu. |

Dùng `cell_area_um2` khi `area_check=MATCH`. Nếu hiện `REVIEW`, kiểm tra
lại LEF và báo cáo trước khi tính overhead. Slack và TNS trong bảng dùng ps.
Xem riêng `violating_paths` và `setup_slack_ps` kể cả khi GLS đã PASS.
Gói nằm ngoài repo, không bị `make clean` xóa. Giữ trong lab vì netlist và
log có thể chứa thông tin nội bộ. Script không sao chép Liberty, LEF, model
Verilog, file license hay file thực thi VVP. Lưu thêm một bản trên vùng
backup của lab và chạy lại `sha256sum -c SHA256SUMS` tại bản đó.

## 8. Chạy mới toàn bộ

```bash
make genus-check && make asic-golden CORNER=typical PERIOD_NS=10
```

Lệnh này dùng chính đường dẫn được tạo trong từng bước Genus, GLS và report.
Nó dừng nếu một bước lỗi. Mỗi lần thành công tạo thêm một gói evidence.
Không cần chạy lệnh này nếu chỉ muốn lưu lại một netlist cũ.

<a id="clean"></a>

## Bước 6 của roadmap ASIC — AEGIS-AES Clean synthesis

Mục tiêu là tổng hợp [`aegis_aes_top`](../../rtl/aegis/aegis_aes_top.v)
bằng Genus ở cùng điều kiện với Golden. Giữ nguyên GPDK045, `typical.lib`,
`gsclib045.lef`, [SDC](golden.sdc.in), chu kỳ 10 ns và chuỗi
`syn_generic`, `syn_map`, `syn_opt`. Các output bảo mật cũng chịu ràng buộc
I/O. Thiết kế dùng reset bất đồng bộ. Cần kiểm tra recovery/removal ở bước STA.

[Filelist clean](clean.f) chỉ chọn 3 file hỗ trợ từ secworks và 10 file
AEGIS với core có tap, năm monitor và TRU. Header `aegis_defs.vh` được đọc
qua đường dẫn include và có SHA-256 trong summary. Cấu hình mặc định giữ
`EN_ORC=1` và `ENABLE_T03=0`. Hai target chỉ nhận `CASE=clean`.
Thư mục clean và con trỏ `last_run.txt` tách biệt với Golden.

### Cập nhật checkout và kiểm tra đầu vào

Trong SSH vào lab, xác nhận nhánh `verif/repro-baseline` và kiểm tra thay đổi
cục bộ trước khi pull. Giữ lại các lần chạy cũ.

```bash
cd /home/thinh_work/AEGIS-AES-genus
git status -sb
git pull --ff-only origin verif/repro-baseline
git log -1 --oneline
command -v genus
python3 --version
export GPDK="$HOME/cadence/installs/DDI251/INNOVUS251/share/FoundationFlows/EXAMPLES/INNOVUS/DESIGN/GPDK/LIBS/GPDK045"
make genus-clean-check CASE=clean CORNER=typical PERIOD_NS=10
```

Kiểm tra top `aegis_aes_top`, 13 nguồn, có LEF và `PREFLIGHT OK`. Bước này
chưa mượn license. Nếu chỉ có cảnh báo Liberty thiếu area, tiếp tục chạy với
LEF. Không dùng `NO_LEF=1` để so sánh với Golden có LEF.

### Chạy Genus

```bash
make genus-clean CASE=clean CORNER=typical PERIOD_NS=10
```

Lệnh in `RUN_DIR` ngay khi tạo thư mục. Có thể theo dõi từ một phiên SSH khác
với `tail -f "$CLEAN/synthesis.log"` sau khi gán `CLEAN` bằng đường dẫn đó.
Nếu lệnh thất bại, xem `summary.json`, `elaborated.rpt` nếu đã tạo và
`tail -n 80 "$CLEAN/synthesis.log"`. Không dùng lần thất bại để tính overhead.

### Kiểm tra và lưu kết quả

Sau khi lệnh hoàn tất, khi chỉ chạy một job, lấy đường dẫn bằng con trỏ dưới đây.
Nếu chạy song song, gán `CLEAN` trực tiếp từ `RUN_DIR` của đúng job.

```bash
CLEAN=$(cat build/cadence/genus/clean/last_run.txt)
echo "$CLEAN"
(cd "$CLEAN" && sha256sum -c SHA256SUMS)
cat "$CLEAN/summary.json"
cat "$CLEAN/elaborated.rpt"
head -n 55 "$CLEAN/qor.rpt"
head -n 35 "$CLEAN/timing.rpt"
```

- `RUN_COMPLETE` xác nhận quy trình đã tạo và đọc được đầu ra. Xem
  `qor.area_check`, `qor.setup_slack_ps`, `qor.tns_ps` và `qor.violating_paths`
  để đánh giá diện tích và setup. Slack âm được giữ nguyên để điều tra.
- `elaborated.rpt` liệt kê hierarchy trước tối ưu. Script yêu cầu `u_core`,
  `u_klg`, `u_fic`, `u_rcm`, `u_red`, `u_orc` và `u_tru`. Không áp đặt
  giữ nguyên hierarchy khi mapping.
- `security_outputs` ghi `PATH` khi thấy endpoint và slack trong báo cáo
  riêng sau mapping. `sec_status_0.rpt` tới `sec_status_4.rpt` lần lượt ứng với
  KLG, FIC, RCM, RED, ORC. Bit 5–7 dự phòng. Xem thêm `sec_alarm.rpt` và
  `sec_warning.rpt`. Với `REVIEW`, đọc file tương ứng, kiểm tra port và
  constraint trước khi kết luận. Có đường timing tới một cổng chưa đủ để
  xác nhận hành vi hoặc chứng minh toàn bộ logic monitor còn nguyên.
- Giữ `aegis_aes_top.v` và `aegis_aes_top.sdc` cho bước sau. Các target
  `gls-golden` và `report-golden` chỉ dùng cho Golden. Bước 6 chưa chạy clean GLS.

Trước khi chạy `make clean`, có thể lưu riêng các file đã kiểm checksum
dưới thư mục evidence của lab. Chỉ chạy sau khi kiểm tra đúng thư mục clean.
Thư mục đích mới có quyền riêng tư. Không đưa log và netlist lên GitHub.

```bash
(
    set -e
    BASE=/home/thinh_work/AEGIS-AES-evidence/clean-synth
    mkdir -p "$BASE"
    SAVE=$(mktemp -d "$BASE/$(basename "$CLEAN").XXXXXX")
    cd "$CLEAN"
    sha256sum --quiet -c SHA256SUMS
    cp SHA256SUMS summary.json *.rpt aegis_aes_top.v aegis_aes_top.sdc input.sdc sources.list synthesis.log "$SAVE/"
    cd "$SAVE"
    sha256sum --quiet -c SHA256SUMS
    echo "CLEAN_EVIDENCE=$SAVE"
)
```

Để đối chiếu điều kiện với gói Golden đã lưu, chọn đúng thư mục Golden
nếu có nhiều thí nghiệm. Lệnh dưới đây dùng gói gần nhất trong lab.

```bash
GOLD=$(cat ../AEGIS-AES-evidence/golden/last_run.txt)
python3 - "$GOLD/genus/summary.json" "$CLEAN/summary.json" <<'PY'
import json, sys
from pathlib import Path
gold, clean = (json.loads(Path(p).read_text()) for p in sys.argv[1:])
for key in ("corner", "period_ns", "lib_sha256", "lef_sha256", "sdc_sha256"):
    print(key, "MATCH" if gold[key] == clean[key] and gold[key] is not None else "REVIEW")
PY
```

Kiểm tra thêm phiên bản Genus. Chênh lệch diện tích bao gồm cả khác biệt về
wrapper, điều khiển giao dịch và logic bảo vệ. Cần clean GLS và kiểm tra
giao diện trước khi dùng chênh lệch làm kết quả nghiên cứu.

<a id="compare"></a>
## Bước 7–9 của roadmap ASIC — Clean GLS, evidence và so sánh

Chạy tại checkout có sẵn hai thư mục Genus. Lệnh dưới đây dùng Icarus và
model như ở phần Golden. Mỗi lần chạy tạo gói mới, không gọi Genus hay Innovus.
Trên máy dùng chung nên chạy tuần tự và giữ thư mục riêng.

```bash
cd /home/thinh_work/AEGIS-AES-genus
cat build/cadence/genus/{golden,clean}/last_run.txt
(umask 077 && nice -n 10 make asic-compare)
```

Trước khi chạy, đối chiếu hai đường dẫn. Khi có nhiều job, truyền trực tiếp
`GOLDEN_RUN=...` và `CLEAN_RUN=...` cho `make asic-compare`. Lệnh lấy cố định
hai đường dẫn từ đầu. Với Golden đời đầu chưa có hash khi synthesize, cần
gói Golden đã xác minh cho đúng run (`GOLDEN_EVIDENCE=...`, mặc định lấy
từ `../AEGIS-AES-evidence/golden/last_run.txt`). Script kiểm tra gói và so
tất cả hash đầu ra Genus với lần GLS trước. Mốc hash đầu tiên vẫn là GLS.

### 7. Functional GLS

Có thể chạy riêng từng mục thay cho lệnh gộp.

```bash
make gls-clean CASE=clean RUN_DIR="$(cat build/cadence/genus/clean/last_run.txt)"
```

Testbench dùng chung chỉ đọc cổng ngoài. Sau kiểm tra reset, cả hai bản
phải trả đúng 50 kết quả theo thứ tự (2 FIPS, 16 KAT và 32 dòng MCT đầu).
Chấm dữ liệu và valid trong cả các chu kỳ chờ, đổi khóa và sau giao dịch cuối.
Đo từ cạnh lên nhận block đến cạnh lên phát kết quả mới, lấy mẫu ở cạnh
xuống kế tiếp. Không tính nạp khóa. File `gls.json` ghi 50 độ trễ theo chu kỳ.

Riêng Clean, trước reset giữa chừng, một block toàn 0 phải tạo cảnh báo
RED, status 0x08, không alarm. Reset xóa cảnh báo. Trong 50 giao dịch
sau đó, alarm, warning và status phải luôn bằng 0. Đây là kiểm tra cho
đúng tập dữ liệu này. X hoặc Z trên các cổng được chấm cũng gây lỗi.
Dùng `-gno-specify -Ttyp`, không SDF. Chu kỳ testbench 10 ns không xác nhận timing.

### 8. Lưu evidence

```bash
make report-clean GLS_DIR="$(cat build/gls/clean/last_run.txt)"
```

Thư mục `../AEGIS-AES-evidence/clean/` giữ từng gói ở chế độ 0700.
Gói có toàn bộ báo cáo và checksum Clean, netlist, SDC, log, manifest,
`metrics.json` và `metrics.csv`. Không đóng gói model Cadence hay binary mô phỏng.
Đường dẫn GLS Clean tách biệt với Golden. Kiểm tra gói ngay cả sau khi đã
dọn build. Chỉ con trỏ đến lần chạy gần nhất thay đổi.

### 9. So sánh hai gói đã lưu

Nếu log Golden cũ thiếu latency, chạy lại GLS trên chính netlist đã có
bằng `make gls-golden && make report-golden` hoặc dùng lệnh gộp ở trên.

```bash
make compare-asic
BASE=/home/thinh_work/AEGIS-AES-evidence
for kind in golden clean comparison
do
    D=$(cat "$BASE/$kind/last_run.txt") && (cd "$D" && sha256sum -c SHA256SUMS) || break
done
cat "$(cat "$BASE/comparison/last_run.txt")/comparison.csv"
```

Có thể chỉ định `GOLDEN_EVIDENCE=...` và `CLEAN_EVIDENCE=...` cho
`make compare-asic`. Lệnh này dùng trực tiếp các gói, không cần build hay simulator.
Phải khớp corner, chu kỳ, điện áp, nhiệt độ, phiên bản công cụ, hash Liberty,
LEF, SDC đầu vào, model, testbench và vector. Kiểm tra lại checksum và QoR,
yêu cầu area khớp LEF. Khác điều kiện hoặc thiếu latency thì dừng.

Gói `comparison/` lưu `comparison.json` gồm đường dẫn và hash của hai manifest,
`comparison.csv` và `latency.csv` từng block. Delta = Clean − Golden.
Phần trăm thay đổi = 100 × delta / Golden. Slack tính theo ps, không suy ra
Fmax từ slack. PASS của phép so sánh chỉ xác nhận dữ liệu có thể so sánh.
Đọc riêng slack, TNS và số path vi phạm. Diện tích cell là ước lượng pre-layout
cho toàn thiết kế gồm cả wrapper. Chưa đo power, chưa tách chi phí từng monitor.
Giữ các gói trong lab, không đưa log, netlist hoặc file công nghệ lên GitHub.

<a id="ablation"></a>

## Bước 10 của roadmap ASIC — Monitor Ablation Study

Câu hỏi cần đo là diện tích cell của **toàn thiết kế** thay đổi bao nhiêu
khi lần lượt bỏ một monitor khỏi bản Clean. Mỗi phép đo bắt đầu từ cùng
một bản Clean đầy đủ. Dòng `none` dùng trực tiếp kết quả Clean đã xác minh
ở bước 9. Năm dòng còn lại là năm lần tổng hợp riêng.

### Chạy tại lab

Dùng checkout Git sạch, gói so sánh ở bước 9 cùng hai gói nguồn Golden và
Clean. Giữ nguyên các gói đó, mã nguồn và checkout cho tới khi kết thúc.

```bash
cd /home/thinh_work/AEGIS-AES-genus
git status -sb
make ablation-check && make -j1 ablation
```

`ablation-check` kiểm tra checksum của các gói, RTL, filelist, Tcl, SDC,
testbench, vector, Liberty, LEF và model cell. Nó kiểm tra Icarus và tìm
Genus trên PATH mà chưa mượn license. Mặc định lấy gói từ
`../AEGIS-AES-evidence/comparison/last_run.txt`. Để chọn gói khác, truyền
`COMPARISON_DIR` bằng đường dẫn tuyệt đối đến thư mục chứa `comparison.json`
cho cả hai lệnh. Chỉ dùng `CASE=clean`, `CORNER=typical`, `PERIOD_NS=10` và LEF.

[Script](../../scripts/monitor_ablation.py) chạy tuần tự với `nice -n 10`,
khóa riêng cho study, tối đa 45 phút cho mỗi lệnh Genus. Từng lượt chạy
RTL → Genus → functional GLS. Genus dùng cùng thư viện GPDK045, SDC và
các bước tối ưu như Clean. Script kiểm tra phiên bản Genus, hierarchy khi
elaborate, clock, số cell và đối chiếu diện tích với LEF. Nó chỉ tạo top
đo diện tích và testbench trong thư mục riêng, giữ nguyên RTL của repo.

Cả RTL và GLS dùng Icarus, kiểm tra 50 kết quả ở cổng ngoài và so latency
từng block với Clean. Khi đo RED, testbench kiểm tra trạng thái yên lặng
ở phép thử trước reset. Với bốn lượt còn lại, giữ kiểm tra cảnh báo RED
như bước 7. GLS dùng `-gno-specify -Ttyp`, không có SDF. Phạm vi kiểm tra
là giao dịch AES trên tập vector đã chọn. Chưa đánh giá hiệu quả bảo vệ,
power, tương đương hình thức hoặc timing sau layout.

### Xác minh và đọc evidence

Chép lại `STUDY_DIR` được in khi bắt đầu. Sau khi thấy `[PASS]`, đối chiếu
đường dẫn đó với kết quả của `echo` dưới đây. Nếu có nhiều lần chạy, dùng
đúng `STUDY_DIR` của lần cần xem.

```bash
BASE=/home/thinh_work/AEGIS-AES-evidence/ablation
D=$(cat "$BASE/last_run.txt") && echo "$D"
(cd "$D" && sha256sum --quiet -c SHA256SUMS && cat ablation.csv)
```

`last_run.txt` chỉ cập nhật sau khi đủ năm lượt và xác minh checksum.
`last_attempt.txt` trỏ đến lần gần nhất đã tạo thư mục, kể cả khi chưa xong.
Xem `study.json` để biết commit, điều kiện, trạng thái và những lượt đã xong.
`reference.json` lưu dữ liệu so sánh bước 9. Mỗi thư mục con có đầu vào
được sinh, log RTL và GLS, log Genus, báo cáo, netlist, SDC, `result.json`
và `SHA256SUMS`. Nếu bị ngắt, giữ nguyên thư mục để chẩn đoán. Chạy lại tạo
thư mục mới. Giữ toàn bộ evidence tại lab.

| Cột trong `ablation.csv` | Diễn giải |
| --- | --- |
| `omitted` | Monitor được bỏ trong lần tổng hợp này. `none` là Clean đầy đủ. |
| `cell_area_um2` | Tổng diện tích standard cell sau mapping, đơn vị µm². |
| `saved_um2` | Diện tích Clean trừ diện tích bản thử. Giá trị âm nghĩa là bản thử lớn hơn. |
| `saved_pct_clean` | 100 × `saved_um2` / diện tích Clean. |
| `overhead_pct_golden` | 100 × (diện tích bản thử / diện tích Golden − 1). |
| `setup_slack_ps`, `tns_ps`, `violating_paths` | Setup pre-layout. Đọc riêng các cột này kể cả khi GLS đạt. |

**Không cộng năm chênh lệch.** Genus tối ưu lại cả thiết kế và có thể
chia sẻ logic giữa các khối. Phép đo KLG vẫn tính một thanh ghi để giữ
thời điểm trả kết quả. Phép đo ORC bao gồm thay đổi xử lý tham chiếu trong
KLG. Vì vậy mỗi dòng là chi phí biên trong cấu hình đang xét. Chênh lệch
nhỏ cần được kiểm tra độ lặp lại trước khi xếp hạng.

<a id="multicorner"></a>

## Bước 11 của roadmap ASIC — Multi-corner synthesis

So sánh Golden và Clean ở cùng chu kỳ 10 ns, cùng LEF và cùng bộ vector.
Mỗi dòng là một lần Genus tổng hợp độc lập, kể cả hai dòng typical.
Bước này giữ nguyên cả năm monitor của Clean.

| Corner GPDK045 | Điện áp | Nhiệt độ | Liberty |
| --- | ---: | ---: | --- |
| slow | 1,08 V | 125 °C | `slow.lib` |
| typical | 1,20 V | 25 °C | `typical.lib` |
| fast | 1,32 V | 0 °C | `fast.lib` |

Trong bộ thư viện ví dụ tại lab, `slow.lib` khai báo `gpdk045bc`,
`fast.lib` khai báo `gpdk045wc`, còn `typical.lib` khai báo `typical`.
Script đọc tên logic từ chính Liberty và kiểm tra riêng trường
`Operating conditions` trong báo cáo của Genus. Khi đã đọc LEF, báo cáo
có thể liệt kê thêm `physical_cells`. Dùng thông số PVT và điều kiện
đã xác minh để gán corner, không suy từ hậu tố của tên thư viện.

### Chạy trên lab

Từ checkout sạch trên nhánh `verif/repro-baseline`, dùng môi trường của bước 6–9.
Kiểm tra tải và dung lượng trước khi chạy. `multicorner-check` đọc đầu vào
và kiểm tra công cụ trên PATH mà chưa chạy Genus.

```bash
cd /home/thinh_work/AEGIS-AES-genus
git status -sb
uptime
df -h .
make multicorner-check && make -j1 multicorner
```

[Script](../../scripts/multicorner.py) dùng `nice -n 10`, có khóa riêng,
chạy tuần tự sáu lượt, tối đa 45 phút mỗi lần gọi Genus. Đợi tới dòng
`COMPLETE`. Giữ nguyên checkout và thư viện trong suốt quá trình.
Ghi lại `STUDY_DIR` để đối chiếu. Thư mục tạm dưới `build/multicorner/`
tách biệt với các lần chạy đơn. Không thay đổi con trỏ của bước 6–10.

### Kiểm tra evidence

```bash
BASE=/home/thinh_work/AEGIS-AES-evidence/multicorner
D=$(cat "$BASE/last_run.txt") && echo "$D"
(cd "$D" && sha256sum --quiet -c SHA256SUMS && cat multicorner.csv)
```

`last_run.txt` chỉ cập nhật sau khi đã xác minh đủ sáu gói và ba phép so sánh.
Nếu gặp lỗi, đọc `study.json` ở thư mục do `last_attempt.txt` trỏ tới, log
của từng thiết kế và đường dẫn scratch. Mỗi lần chạy tạo thư mục mới.
Giữ netlist, báo cáo và log tại lab.

- `multicorner.csv` chứa sáu dòng. `overhead_pct` của Clean bằng
  100 × (diện tích Clean / diện tích Golden − 1) tại **cùng corner**.
  Diện tích cell tính theo µm² và được đối chiếu với LEF.
- Mỗi corner có `golden/`, `clean/` và `comparison/`. Đọc `timing.rpt`,
  `qor.rpt`, `comparison.csv` và `latency.csv` khi cần kiểm tra từng kết quả.
  Script kiểm tra thư viện trong báo cáo diện tích, các hash đầu vào và độ
  trễ từng giao dịch của cùng một thiết kế giữa các corner.
- `setup` là `VIOLATED` khi slack hoặc TNS âm, hoặc số path vi phạm dương.
  Một lần chạy hoàn tất vẫn có thể vi phạm setup. Đơn vị thời gian trong báo cáo là ps.
- Cả sáu netlist dùng cùng model chức năng `typical.v` theo mặc định.
  Icarus kiểm tra 50 kết quả với `-gno-specify -Ttyp`, không SDF.
  Corner áp dụng cho tổng hợp và ước lượng setup pre-layout.
  Chưa kiểm tra hold, MMMC trên cùng netlist, timing sau routing hay signoff.

<a id="stratus-gls"></a>

## Bước 12.3 — Functional GLS với STRATUS GPDK045 SVT

Chạy lại mỗi netlist Golden và Clean từ ba corner tổng hợp của bước 11
với cả hai model Verilog `fast_vdd1v2_basicCells.v` và
`slow_vdd1v2_basicCells.v` trong `gsclib045_svt/verilog/`. Mặc định
`STRATUS_GPDK` trỏ tới
`$HOME/cadence/installs/STRATUS2502/share/stratus/techlibs/GPDK045`.
Chỉ dùng các model có sẵn tại lab. Không đưa thư viện hay evidence lên GitHub.

Từ checkout sạch cùng cấp với `AEGIS-AES-evidence/`, kiểm tra tải trước khi chạy.
Có thể đặt `MULTICORNER_DIR` thành đường dẫn tuyệt đối đến lần chạy bước 11
cụ thể. Mặc định script đọc `multicorner/last_run.txt` khi bắt đầu.

```bash
uptime
df -h .
make stratus-gls-check && make -j1 stratus-gls
```

[Script](../../scripts/stratus_gls.py) xác minh checksum, các báo cáo Genus,
testbench, vector và kết quả gốc. Script dùng khóa riêng, chạy tuần tự với
`nice -n 15` và giới hạn mỗi lệnh Icarus ở 300 giây. Biến `CELL_MODEL`
của các bước trước không thay đổi hai model được chọn. Không gọi Genus,
Innovus hay Quantus. Không thay đổi netlist và các con trỏ bước 11.

Một lượt cần đúng 50 kết quả và 50 latency khớp từng block với chính
netlist đó ở bước 11. Clean còn kiểm tra cảnh báo RED, reset và các
chân security. Tổng 600 kết quả là 12 lần chạy **cùng 50 vector**.
Các nhãn `fast` và `slow` ở cột model chỉ chọn file Verilog.
Hai file có thể trùng nội dung. Vẫn chạy từng đường dẫn để lưu log riêng.
Trong `study.json`, đọc `unique_model_count` và `unique_netlist_model_pairs`
để đếm nội dung thực sự khác nhau theo SHA-256. Hai lượt trùng hash
netlist và model chỉ là phép lặp.
Icarus dùng `-gno-specify -Ttyp`, không SDF. Kết quả chỉ kiểm tra chức năng
trên các vector này. Cần đánh giá riêng timing, RC, diện tích và power
khi đổi LEF hoặc Liberty.

```bash
B=/home/thinh_work/AEGIS-AES-evidence/stratus-gls
D=$(cat "$B/last_run.txt") && echo "$D"
(cd "$D" && sha256sum --quiet -c SHA256SUMS && cat results.csv)
```

Mỗi lần chạy có `study.json`, thông tin nguồn bước 11 và hash của hai model.
Bên dưới `<corner tổng hợp>/<design>/<model>/` có `compile.log`,
`simulation.log` và `gls.json` (lệnh, phiên bản tool, hash và latency).
`last_run.txt` chỉ cập nhật sau khi đủ 12 lượt và xác minh checksum.
Khi lỗi, đọc `last_attempt.txt` và `study.json` trước khi chạy lại.
Không dùng kết quả của lần trước để kết luận về lần thử bị lỗi.
