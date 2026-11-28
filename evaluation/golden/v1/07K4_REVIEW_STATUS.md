# TASK07K.4 · Review ledger và freeze 13 case

**Bản đối chứng `07K4-golden-13-v1` đã được đóng băng từ Golden `07K3-v2.1`.** Tập này chứa nguyên hàng dữ liệu của 13 case theo đúng thứ tự phiếu duyệt. Tệp 60 case gốc vẫn có cùng SHA-256. Có 47 case ngoài đợt review và 0 nhãn có đủ bằng chứng phê duyệt để chấm legal accuracy. [Bản freeze](artifacts/07K4_GOLDEN_13_FREEZE.json) · [Ledger](artifacts/07K4_HUMAN_REVIEW_LEDGER.json)

## Quyết định đã ghi nhận

| Feedback người dùng | Số case | Phê duyệt chính thức |
|---|---:|---|
| Đồng ý nội dung bản ban đầu | 12 | Chờ phê duyệt từng nhãn |
| Yêu cầu sửa `07H-L1-06` | 1 | Bản sửa v2.1 đã qua kiểm chứng offline và được người dùng báo ChatGPT nghiệm thu TASK07K.3.2. Ledger chưa có quyết định human approval cho bản sửa. |
| Ngoài đợt review | 47 | Chưa review |

Ledger lưu mức đồng ý về nội dung, nguồn và phiên bản của quyết định. Danh tính người duyệt, ngày ký và chữ ký có giá trị null. Quy trình đánh giá của dự án yêu cầu xác nhận nhãn từ người duyệt cùng thông tin review và căn cứ pháp lý phù hợp. [Feedback TASK07K.3.2](artifacts/07K3_LABEL_CHANGELOG.json) · [Yêu cầu đánh giá](artifacts/06_EVAL_USAGE.md) · [Phiếu review theo trường](07H1_GOLDEN_REVIEW_PACK.md)

## Phạm vi đối chứng

Cả 13 case có căn cứ đã kiểm chứng **nguyên văn trong snapshot**. Validator kiểm tra 43 trường nguồn phân biệt, gồm owner, JSON pointer, hash nguyên văn và hash của tài liệu đã ghim. Phạm vi kiểm chứng này hỗ trợ đối chứng việc truy xuất hoặc bảo toàn đoạn nguồn. Legal applicability và human approval có điều kiện riêng.

| Phạm vi | Case | Giới hạn |
|---|---|---|
| Đối chiếu trực tiếp nguyên văn | `07A-23`, `07A-24`, `07A-25` | Đọc điều khoản chuyển tiếp, các mốc thi hành và trách nhiệm thi hành theo 236. Việc áp dụng vào hồ sơ cụ thể cần xác định phạm vi và thời điểm. |
| Trả lời theo điều kiện rồi làm rõ | `07H-L1-06` | Giữ hai mốc 01/01/2025 và 01/07/2026. Cần ngày cấp, loại xe, nhiệm vụ và sự phù hợp theo nhánh xe quân đội. Dùng 151 trong phạm vi nguyên văn bản gốc. |
| Chưa xác minh áp dụng vào tình huống | `07H-L1-02`, `07H-L2-02`, `07H-L3-02`, `07H-L4-01`, `07H-L4-02`, `07H-L6-01`, `07H-L6-02` | Kiểm tra tình tiết, thời điểm vi phạm và văn bản liên quan như 238 theo hồ sơ v2.1. |
| Cần phân xử nguồn hoặc phạm vi | `07H-L3-04`, `07H-L5-02` | Cần xử lý dẫn chiếu về thời hiệu và việc sử dụng dữ liệu ở L3-04. L5-02 thiếu 184 và còn mapping cần duyệt trước khi hợp nhất. |

TASK07J có thể đọc `cases` và dùng `case_ids` làm thứ tự. Chỉ `query` và `history` là đầu vào từ mỗi case. Các nhãn kỳ vọng, ngày fixture và source passages phục vụ đối chiếu sau khi có kết quả. Hai danh sách case đủ điều kiện cho official Gold và legal accuracy hiện đều rỗng. [Snapshot evidence](artifacts/07K3_SOURCE_EVIDENCE.json) · [Phiếu duyệt v2.1](07K3_REVIEW_13_CASES_v2.md)

## Kiểm tra offline

- SHA-256 của tệp freeze là `35fa0d473a329995f01b4d97f58ee9afe5b7c287ba50131868fa3ff3fe105bf0`. File lưu thêm hash canonical của danh sách 13 case và hash từng case.
- Chạy `python codex_reports/artifacts/07K4/verify.py --zip codex_reports/artifacts/07K4_REVIEW_EVIDENCE.zip`. Validator đối chiếu manifest, phiên bản, 13 hàng freeze với bản gốc, 47 ID chưa review và điều kiện phê duyệt. ZIP chứa snapshots cần thiết để kiểm tra độc lập. [ZIP evidence](artifacts/07K4_REVIEW_EVIDENCE.zip)

**Tóm tắt gửi ChatGPT.** Freeze giữ nguyên 13 nhãn Golden v2.1, ghi 12 quyết định đồng ý nội dung và 1 yêu cầu sửa đã qua kiểm chứng kỹ thuật. Cả 60 case giữ trạng thái nhãn gốc. Official legal accuracy có 0 case đủ điều kiện. TASK07K.4 dừng để review.

