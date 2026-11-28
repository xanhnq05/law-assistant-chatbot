# Evaluation Assets — Law Assistant Chatbot

Thư mục `evaluation/` là **nguồn chính thức duy nhất** cho tài sản đánh giá dài hạn của dự án, được quản lý trực tiếp trong Git (không nằm trong `/codex_reports/` vốn bị `.gitignore`).

## Cấu trúc thư mục

```text
evaluation/
├── README.md                         # Tài liệu này
├── golden/
│   ├── v1/                           # Bản đóng băng bất biến 07K4-golden-13-v1 (KHÔNG SỬA ĐÈ)
│   │   ├── 07K4_GOLDEN_13_FREEZE.json
│   │   ├── 07K4_HUMAN_REVIEW_LEDGER.json
│   │   ├── 07K4_REVIEW_EVIDENCE.zip
│   │   ├── 07K4_REVIEW_STATUS.md
│   │   ├── manifest.json
│   │   ├── SHA256SUMS.txt
│   │   └── README.md
│   └── scripts/
│       ├── verify.py                 # Kiểm chứng toàn vẹn offline (stdlib only, không cần codex_reports/)
│       └── build.py                  # Script tái tạo đối chứng (có khóa bảo vệ v1 bất biến)
└── datasets/
    ├── amendment_cases/              # Tách riêng bộ case đối chiếu sửa đổi (VD: 12 case Nghị định 184)
    └── regression_cases/             # Tách riêng bộ fixture replay / regression (VD: 6 case replay)
```

> **Nguyên tắc phân tách tập dữ liệu:** Không trộn 13 Golden Cases (`evaluation/golden/v1/`) với bộ 12 case Nghị định 184 (`evaluation/datasets/amendment_cases/`) hoặc fixture replay 6 case (`evaluation/datasets/regression_cases/`).

## Thông tin định danh Golden Dataset chính thức

- **Đường dẫn chính thức:** `evaluation/golden/v1/07K4_GOLDEN_13_FREEZE.json`
- **Dataset ID (`freeze_version`):** `07K4-golden-13-v1`
- **Label version:** `07K3-v2.1`
- **Số lượng case:** `13` (đóng băng từ tập ứng viên 60 case; 47 case còn lại ở trạng thái `NOT_REVIEWED`)
- **Trạng thái human review:** `0` nhãn `human_verified` (`pending_human_review`, `official_legal_accuracy_case_ids: []`, `official_gold_case_ids: []`). Chỉ dùng cho **FIXED_DIAGNOSTIC_COMPARISON** và kiểm chứng đối chiếu văn bản nguồn cho tới khi có phê duyệt chuyên môn pháp lý độc lập.
- **Lưu ý về file thiếu lúc migration:** `Golden_Review_13_Cases.xlsx` không tồn tại trong repository hay bất kỳ archive nào trước TASK07G4M; các phiếu duyệt thực tế đang lưu nguyên vẹn trong `07K4_REVIEW_EVIDENCE.zip` (`codex_reports/07K3_REVIEW_13_CASES_v2.md` và `codex_reports/07H1_GOLDEN_REVIEW_PACK.md`). Không tạo tệp thay thế giả.

## Kiểm tra checksum và tính toàn vẹn

Chạy từ thư mục gốc dự án hoặc từ bất kỳ thư mục làm việc nào (chỉ cần thư viện chuẩn Python 3, không cần `codex_reports/`):

```bash
python evaluation/golden/scripts/verify.py
```

Hoặc kiểm tra trực tiếp tệp archive độc lập:

```bash
python evaluation/golden/scripts/verify.py --zip evaluation/golden/v1/07K4_REVIEW_EVIDENCE.zip
```

Hoặc kiểm tra SHA-256 trên Linux/macOS/Git Bash:

```bash
(cd evaluation/golden/v1 && sha256sum -c SHA256SUMS.txt)
```

## Cách chạy đánh giá với Golden Dataset v1

1. Chạy `python evaluation/golden/scripts/verify.py` trước mọi đợt đánh giá để bảo đảm tệp freeze chưa bị thay đổi.
2. Đọc `evaluation/golden/v1/07K4_GOLDEN_13_FREEZE.json`:
   - Duyệt theo đúng thứ tự `case_ids` (13 case).
   - **Chỉ truyền `query` và `history`** làm đầu vào runtime của pipeline RAG (`runtime_input_fields: ["query", "history"]`, `fixture_date_injected: false`).
   - Sử dụng `exact_required_passages`, `optional_supporting_passages`, `expected_source_documents`, và `review_ledger` chỉ ở bước chấm sau khi pipeline đã trả kết quả.
3. Không công bố điểm "Official Legal Accuracy" từ `v1` khi `official_legal_accuracy_case_ids` còn rỗng (`0` nhãn `human_verified`).

## Quy trình tạo phiên bản mới (`v2`)

**TUYỆT ĐỐI KHÔNG SỬA ĐÈ `evaluation/golden/v1/`.**

Khi cần bổ sung case, cập nhật nhãn sau thẩm định pháp lý hoặc nâng cấp corpus:

1. Tạo thư mục mới `evaluation/golden/v2/` (giữ nguyên toàn bộ byte của `v1/`).
2. Ghi rõ `upstream_dataset` hoặc `parent_freeze_version: "07K4-golden-13-v1"` cùng `changelog.json` mô tả từng trường thay đổi.
3. Đính kèm `HUMAN_REVIEW_LEDGER.json` có đủ danh tính người duyệt, ngày ký và phạm vi phê duyệt nếu nâng cấp trạng thái `human_verified`.
4. Sinh `manifest.json` và `SHA256SUMS.txt` cho `v2/`, sau đó chạy verifier mới kiểm chứng toàn vẹn trước khi công bố.
