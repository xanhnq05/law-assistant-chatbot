# GOLDEN DATASET v2 — DRAFT (TASK07G4Q)

> **Đây là bản DRAFT, CHƯA FREEZE.** Mọi nhãn đang ở trạng thái `UNREVIEWED`. Không dùng làm baseline chấm điểm cho tới khi người dùng review và xác nhận.

## 1. v2 khác gì so với v1

| | Golden v1 | Golden v2 (DRAFT) |
|---|---|---|
| Số case | 13 | 18 (13 gốc + 5 bổ sung) |
| Nhóm | 1 | 2 (`original-13`, `supplemental`) — chấm riêng để so sánh công bằng |
| Corpus | 151, 168, 236 | 151, 168, 184, 236 (NĐ184 đã `DEMO_READY`) |
| Trạng thái nhãn | `pending_human_review` | `UNREVIEWED` (tất cả 18) |
| Đã freeze | Có (`07K4_GOLDEN_13_FREEZE.json`) | **Không** |
| Human-verified count | 0 | 0 |

### Thay đổi nhãn đề xuất

- `UNCHANGED` — 10 case: `07A-23`, `07A-24`, `07A-25`, `07H-L1-02`, `07H-L2-02`, `07H-L3-02`, `07H-L4-01`, `07H-L4-02`, `07H-L6-01`, `07H-L6-02`
- `EVIDENCE_UPDATED` — 1 case: `07H-L5-02`
- `NEEDS_ADJUDICATION` — 2 case: `07H-L1-06`, `07H-L3-04`
- `NEW_SUPPLEMENTAL` — 5 case: `07Q-S01`, `07Q-S02`, `07Q-S03`, `07Q-S04`, `07Q-S05`

## 2. Cấu trúc thư mục

```
evaluation/golden/v2/
├── GOLDEN_V2_DRAFT.json       # bản JSON máy đọc (18 case)
├── GOLDEN_V2_REVIEW.xlsx       # bảng review tiếng Việt (5 sheet)
├── GOLDEN_V2_REVIEW.md         # bản review dạng markdown (đọc không cần Excel)
├── LEGAL_EVIDENCE.md           # căn cứ pháp lý + trích đoạn + URL nguồn
├── LABEL_CHANGELOG.md          # đối chiếu v1 → v2
├── HUMAN_REVIEW_LEDGER.json    # ledger do người review điền
├── manifest.json               # danh mục + SHA-256 từng file
├── SHA256SUMS.txt              # checksum
└── README.md                   # file này
```

## 3. Tương thích evaluation harness

Mỗi case v2 giữ nguyên toàn bộ trường của v1 (expected_citations, exact_required_passages, expected_response_category, expected_safety_behavior, level, difficulty, history, temporal_applicability ...). Các trường mới được thêm với tiền tố 'v2_' để không va chạm với loader hiện có.

| Khái niệm v1 | Trường trong v2 |
|---|---|
| golden_v1_cases | `cases[].case_id (13 id giữ nguyên)` |
| supplemental_cases | `cases[].case_id (5 id mới, group='supplemental')` |
| group_filter | `cases[].group in {'original-13','supplemental'}` |
| review_status_field | `cases[].v2_review_status (tất cả = UNREVIEWED)` |
| change_class_field | `cases[].v2_change_class` |

Nếu chấm chung, tách 2 nhóm: original-13 so với G4N (9 PASS / 3 PARTIAL / 1 FAIL); supplemental chấm riêng để không làm sai lệch so sánh với v1.

## 4. Quy trình review

1. Mở `GOLDEN_V2_REVIEW.xlsx`.
2. Sheet **13 case gốc** và **Case bổ sung**: chọn `Kết quả review` trong `APPROVE / REQUEST_CHANGES / NEEDS_ADJUDICATION / UNREVIEWED`; ghi chú ở cột cuối.
3. Sheet **Thay đổi nhãn** liệt kê **toàn bộ 18 case** kèm cột so sánh v1 → v2 (căn cứ v1/v2, expected answer v1/v2, safety v1/v2, lý do). Các case `NEEDS_ADJUDICATION` được tô đậm màu.
4. Sheet **Căn cứ pháp lý** cho phép đối chiếu nguyên văn từng điều/khoản kèm URL nguồn.
5. Trả lại file. Xác nhận sẽ được ghi vào `HUMAN_REVIEW_LEDGER.json`.
6. Chỉ khi mọi case đã xác nhận, v2 mới được freeze (không phải trong task này).

## 5. Ranh giới

- `evaluation/golden/v1/` **không bị sửa** — v1 là baseline lịch sử.
- G4Q **không** tự phê duyệt pháp lý và **không** tự đóng case `NEEDS_ADJUDICATION`.
- **Không** lấy câu trả lời chatbot làm expected answer.
- **Không** hardcode pháp luật vào logic ứng dụng.
- Corpus cloud chỉ được **đọc**.
- Không chạy full E2E, không freeze v2, không push GitHub.
