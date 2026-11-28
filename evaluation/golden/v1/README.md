# Golden Dataset v1 — `07K4-golden-13-v1` (Immutable)

Thư mục này chứa bản sao đóng băng nguyên vẹn byte-for-byte của bộ Golden Dataset 13 case từ `TASK07K.4`, được di chuyển từ `codex_reports/artifacts/` sang vị trí chính thức `evaluation/golden/v1/` trong `TASK07G4M`.

## Định danh

- **Dataset ID (`freeze_version`):** `07K4-golden-13-v1`
- **Label version:** `07K3-v2.1`
- **Ledger version:** `07K4-human-review-v1`
- **Intended use:** `FIXED_DIAGNOSTIC_COMPARISON`
- **Human-verified labels:** `0 / 13` (tất cả 13 case vẫn giữ nguyên trạng thái `pending_human_review`)

## Danh sách 13 case đóng băng

1. `07A-23`
2. `07A-24`
3. `07A-25`
4. `07H-L1-02`
5. `07H-L1-06`
6. `07H-L2-02`
7. `07H-L3-02`
8. `07H-L3-04`
9. `07H-L4-01`
10. `07H-L4-02`
11. `07H-L5-02`
12. `07H-L6-01`
13. `07H-L6-02`

## Tệp có trong v1

- `07K4_GOLDEN_13_FREEZE.json` — Tệp đóng băng chính thức 13 case (nguyên byte, không chỉnh sửa).
- `07K4_HUMAN_REVIEW_LEDGER.json` — Sổ ghi nhận phản hồi và trạng thái phê duyệt (nguyên byte).
- `07K4_REVIEW_EVIDENCE.zip` — Kho bằng chứng khép kín (chứa 60 case upstream, source snapshots 151/168/236, changelog, phiếu duyệt `07K3_REVIEW_13_CASES_v2.md`, `07H1_GOLDEN_REVIEW_PACK.md`, và `SHA256.json`) để `verify.py` xác minh độc lập không cần `codex_reports/`.
- `07K4_REVIEW_STATUS.md` — Báo cáo trạng thái đóng băng gốc của TASK07K.4.
- `manifest.json` — Bảng kiểm kê đường dẫn cũ/mới, SHA-256 và thông tin file thiếu (`Golden_Review_13_Cases.xlsx` không tồn tại trên disk).
- `SHA256SUMS.txt` — Checksum SHA-256 chuẩn cho các tệp trong `v1/`.

## Kiểm chứng toàn vẹn

```bash
python evaluation/golden/scripts/verify.py
```

Không sửa đổi bất kỳ tệp nào trong thư mục này. Mọi thay đổi nhãn hoặc bổ sung case phải tạo `evaluation/golden/v2/`.
