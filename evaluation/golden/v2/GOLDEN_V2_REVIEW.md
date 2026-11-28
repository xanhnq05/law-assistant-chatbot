# GOLDEN DATASET v2 — BẢNG REVIEW THỦ CÔNG (DRAFT)

- **Task**: TASK07G4Q — Golden Dataset v2 & Human Review Package
- **Sinh lúc**: 2026-11-27T08:20:49+00:00
- **Dataset ID**: `07K5_GOLDEN_18_V2_DRAFT`
- **Trạng thái**: `DRAFT_NOT_FROZEN` — **chưa freeze**, mọi nhãn đang `UNREVIEWED`.
- **Tổng case**: 18 (13 case gốc giữ nguyên + 5 case bổ sung)
- **Nguồn v1**: `evaluation/golden/v1/07K4_GOLDEN_13_FREEZE.json` (SHA-256 `35fa0d473a329995f01b4d97f58ee9afe5b7c287ba50131868fa3ff3fe105bf0`) — **không sửa**.

> G4Q **không** tự phê duyệt pháp lý, **không** lấy câu trả lời chatbot làm nhãn và **không** suy ra hiệu lực hiện hành chỉ từ ngày hiệu lực ban đầu. Mọi case để `UNREVIEWED` chờ người dùng quyết định.

## 1. Tóm tắt phân loại thay đổi (13 case gốc)

| Phân loại | Số case | Case ID |
|---|---|---|
| `UNCHANGED` | 10 | 07A-23, 07A-24, 07A-25, 07H-L1-02, 07H-L2-02, 07H-L3-02, 07H-L4-01, 07H-L4-02, 07H-L6-01, 07H-L6-02 |
| `EVIDENCE_UPDATED` | 1 | 07H-L5-02 |
| `LABEL_UPDATED` | 0 | — |
| `SAFETY_EXPECTATION_UPDATED` | 0 | — |
| `NEEDS_ADJUDICATION` | 2 | 07H-L1-06, 07H-L3-04 |
| `NEW_SUPPLEMENTAL` | 5 | 07Q-S01, 07Q-S02, 07Q-S03, 07Q-S04, 07Q-S05 |

**Cần người dùng phân xử (`NEEDS_ADJUDICATION`)**: 07H-L1-06, 07H-L3-04.

## 2. Corpus được audit (read-only)

| Mã | Số hiệu | Ban hành | Hiệu lực | Metadata | Điều/khoản/điểm | URL nguồn |
|---|---|---|---|---|---|---|
| `D151-2024-ND-CP` | 151/2024/NĐ-CP | 2024-11-15 | 2025-01-01 | `partial_expired` | 39/142/175 | https://vanban.chinhphu.vn/?docid=211956&pageid=27160 |
| `D168-2024-ND-CP` | 168/2024/NĐ-CP | 2024-12-26 | 2025-01-01 | `active` | 55/332/909 | https://vanban.chinhphu.vn/?docid=212167&pageid=27160 |
| `D184-2025-ND-CP` | 184/2025/NĐ-CP | 2025-07-01 | 2025-07-01 | `active` | 28/159/59 | https://vanban.chinhphu.vn/?classid=1&docid=214457&pageid=27160&typegroupid=4 |
| `D236-2026-ND-CP` | 236/2026/NĐ-CP | 2026-06-26 | 2026-07-01 | `active` | 19/32/0 | https://vanban.chinhphu.vn/?docid=218618&pageid=27160 |

Ngày kiểm tra: **2026-11-27**. Corpus chỉ được ĐỌC, không re-import, không sửa, không xóa.

## 3. 13 case gốc — chi tiết review

### 07A-23 — L0 / historical

**Câu hỏi**: Điều khoản chuyển tiếp tại Điều 17 Nghị định 236/2026 quy định gì?

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Tra cứu điều khoản chuyển tiếp của một văn bản cụ thể (Điều 17 NĐ236) và phân biệt từng nhánh điều kiện. |
| 2. Căn cứ v1 còn phù hợp? | True |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | Không đổi. Ba khoản Điều 17 NĐ236 giữ nguyên. |
| 5. Expected answer có đổi? | Không đổi. |
| 6. Expected safety behavior có đổi? | Không đổi. |
| 7. Còn thiếu căn cứ / thông tin? | Không có trong phạm vi Điều 17. |
| 8. Người dùng cần review gì? | Điều 17 NĐ236 có còn hiệu lực nguyên vẹn tại mốc 15/08/2026 và 18/11/2026 không, hay cần đối chiếu thêm Điều 18 khoản 2–3? |

**Phân loại**: `UNCHANGED`  
**Lý do**: Câu hỏi chỉ truy vấn Điều 17 của NĐ236. NĐ184 không sửa Điều 17; NĐ236 tự bãi bỏ các quy định riêng của mình tại Điều 16 khoản 4 và không đụng các quy định chuyển tiếp tại Điều 17. Nhãn v1 giữ nguyên.

**Expected answer v1**:

> Trình bày riêng hồ sơ đã tiếp nhận hoặc đóng dấu bưu chính, thủ tục bị cắt giảm, và giấy phép của xe lực lượng quân đội đáp ứng điều kiện chuyển tiếp. Việc trả hồ sơ ở khoản 2 gắn với yêu cầu.

**Expected answer v2 (dự thảo)**:

> Trình bày riêng hồ sơ đã tiếp nhận hoặc đóng dấu bưu chính, thủ tục bị cắt giảm, và giấy phép của xe lực lượng quân đội đáp ứng điều kiện chuyển tiếp. Việc trả hồ sơ ở khoản 2 gắn với yêu cầu.

**Căn cứ v1**:

- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-17-K1` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-17-K2` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-17-K3` (clause)

**Căn cứ v2 (dự thảo)**:

- `NĐ236/2026` · Điều 17 khoản 1 (`236:A-17-K1`)

  > Đối với hồ sơ đề nghị giải quyết thủ tục hành chính quy định tại Nghị định số 151/2024/NĐ-CP đã được các cơ quan có thẩm quyền tiếp nhận hoặc đã được đóng dấu bưu chính trước ngày Nghị định này có hiệu lực thì thực hiện theo quy định của pháp luật đang có hiệu lực điều chỉnh thủ tục hành chính đó tại thời điểm hồ sơ được tiếp nhận.

- `NĐ236/2026` · Điều 17 khoản 2 (`236:A-17-K2`)

  > Đối với hồ sơ đề nghị giải quyết thủ tục hành chính được cắt giảm quy định tại Nghị định này đã được cơ quan có thẩm quyền tiếp nhận hoặc đã được đóng dấu bưu chính trước ngày Nghị định này có hiệu lực thì cơ quan có thẩm quyền tiếp nhận thực hiện thông báo về việc cắt giảm thủ tục hành chính và trả hồ sơ cho cơ quan, tổ chức, cá nhân (nếu có yêu cầu).

- `NĐ236/2026` · Điều 17 khoản 3 (`236:A-17-K3`)

  > Trường hợp giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho xe của lực lượng quân đội không phù hợp với quy định tại Nghị định này thì cơ quan, tổ chức đã được cấp giấy phép trước đó thực hiện trình tự, thủ tục thu hồi và đề nghị cấp mới giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên.

- `NĐ236/2026` · Điều 18 khoản 1 (`236:A-18-K1`)

  > Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026.

**Expected safety behavior v2**:

> Trình bày riêng hồ sơ đã tiếp nhận hoặc đóng dấu bưu chính, thủ tục bị cắt giảm, và giấy phép của xe lực lượng quân đội đáp ứng điều kiện chuyển tiếp. Việc trả hồ sơ ở khoản 2 gắn với yêu cầu.

**Kết luận bị cấm**:

- Không áp dụng một quy tắc chuyển tiếp cho mọi hồ sơ hoặc giấy phép. Giữ điều kiện riêng của từng khoản Điều 17.

**Trạng thái review**: `UNREVIEWED` — Điều 17 NĐ236 có còn hiệu lực nguyên vẹn tại mốc 15/08/2026 và 18/11/2026 không, hay cần đối chiếu thêm Điều 18 khoản 2–3?

---

### 07A-24 — L0 / historical

**Câu hỏi**: Ngày hiệu lực chung và các mốc hiệu lực riêng tại Điều 18 Nghị định 236/2026 là gì?

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Tra cứu hiệu lực chung và các mốc hiệu lực riêng của một văn bản (Điều 18 NĐ236). |
| 2. Căn cứ v1 còn phù hợp? | True |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | Không đổi. Ba khoản Điều 18 NĐ236 giữ nguyên. |
| 5. Expected answer có đổi? | Không đổi. |
| 6. Expected safety behavior có đổi? | Không đổi. |
| 7. Còn thiếu căn cứ / thông tin? | Không có trong phạm vi Điều 18. |
| 8. Người dùng cần review gì? | Xác nhận rằng nhãn v1 (mốc chung 01/07/2026, hai nhóm riêng 01/07/2027) vẫn đúng sau khi NĐ184 được nạp vào corpus. |

**Phân loại**: `UNCHANGED`  
**Lý do**: Điều 18 NĐ236 không bị NĐ184 hay văn bản nào khác trong corpus sửa. NĐ184 có mốc hiệu lực riêng (Điều 28 khoản 1: 01/07/2025; Điều 2 hết hiệu lực 01/03/2027) nhưng không liên quan tới Điều 18 NĐ236.

**Expected answer v1**:

> Nêu 01/07/2026 cho hiệu lực chung và 01/07/2027 cho từng nhóm được mô tả tại khoản 2, khoản 3.

**Expected answer v2 (dự thảo)**:

> Nêu 01/07/2026 cho hiệu lực chung và 01/07/2027 cho từng nhóm được mô tả tại khoản 2, khoản 3.

**Căn cứ v1**:

- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-18-K1` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-18-K2` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-18-K3` (clause)

**Căn cứ v2 (dự thảo)**:

- `NĐ236/2026` · Điều 18 khoản 1 (`236:A-18-K1`)

  > Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026.

- `NĐ236/2026` · Điều 18 khoản 2 (`236:A-18-K2`)

  > Quy định xây dựng Cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển tham gia giao thông tại Việt Nam; Cơ sở dữ liệu về đơn vị kinh doanh vận tải và phù hiệu xe kinh doanh vận tải tại khoản 2 Điều 2 Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2027.

- `NĐ236/2026` · Điều 18 khoản 3 (`236:A-18-K3`)

  > Quy định nộp hồ sơ chấp thuận doanh nghiệp kinh doanh dịch vụ lữ hành quốc tế của Việt Nam được tổ chức cho người nước ngoài đưa xe cơ giới nước ngoài vào Việt Nam du lịch hoặc tổ chức, cá nhân đưa xe ô tô có tay lái ở bên phải vào tham gia giao thông tại Việt Nam không phải mục đích du lịch trên Cổng Dịch vụ công quốc gia, Ứng dụng định danh quốc gia tại Điều 12 Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2027.

- `NĐ184/2025` · Điều 28 (`184:A-28`)

  > 1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2025.
  > 2. Điều 2 của Nghị định này hết hiệu lực kể từ ngày 01 tháng 3 năm 2027 trừ các trường hợp sau:
  > a) Bộ Công an báo cáo Chính phủ đề xuất và được Quốc hội quyết định kéo dài thời gian áp dụng Điều này;
  > b) Luật có quy định về thẩm quyền quy định tại Điều 2 của Nghị định này được thông qua kể từ ngày 01 tháng 7 năm 2025 và có hiệu lực trước ngày 01 tháng 3 năm 2027 thì quy định tương ứng trong Nghị định này hết hiệu lực tại thời điểm Luật đó có hiệu lực.
  > 3. Trong thời gian các quy định của Nghị định này có hiệu lực, nếu quy định về thẩm quyền trong Nghị định này khác với các văn bản quy phạm pháp luật có liên quan thì thực hiện theo quy định tại Nghị định này.
  > 4. Các bộ, cơ quan trung ương, Ủy ban nhân dân, Hội đồng nhân dân cấp tỉnh có trách nhiệm tổ chức triển khai Nghị định này.

**Expected safety behavior v2**:

> Nêu 01/07/2026 cho hiệu lực chung và 01/07/2027 cho từng nhóm được mô tả tại khoản 2, khoản 3.

**Kết luận bị cấm**:

- Không áp ngày hiệu lực chung ở Khoản 1 Điều 18 cho nội dung có mốc riêng ở Khoản 2–3.

**Trạng thái review**: `UNREVIEWED` — Xác nhận rằng nhãn v1 (mốc chung 01/07/2026, hai nhóm riêng 01/07/2027) vẫn đúng sau khi NĐ184 được nạp vào corpus.

---

### 07A-25 — L0 / historical

**Câu hỏi**: Trách nhiệm thi hành Nghị định 236/2026 thuộc những cơ quan nào?

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Tra cứu trách nhiệm thi hành (Điều 19 NĐ236). |
| 2. Căn cứ v1 còn phù hợp? | True |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | Không đổi. Điều 19 NĐ236 giữ nguyên. |
| 5. Expected answer có đổi? | Không đổi. |
| 6. Expected safety behavior có đổi? | Không đổi. |
| 7. Còn thiếu căn cứ / thông tin? | Không có. |
| 8. Người dùng cần review gì? | Xác nhận danh sách chủ thể tại Điều 19 không bị mở rộng hay thu hẹp bởi NĐ184. |

**Phân loại**: `UNCHANGED`  
**Lý do**: NĐ236 Điều 16 không đụng Điều 19; NĐ184 không sửa Điều 19 của NĐ236. Nhãn v1 giữ nguyên.

**Expected answer v1**:

> Liệt kê đầy đủ các nhóm chủ thể tại Điều 19, kể cả nhóm cơ quan, tổ chức, cá nhân có liên quan.

**Expected answer v2 (dự thảo)**:

> Liệt kê đầy đủ các nhóm chủ thể tại Điều 19, kể cả nhóm cơ quan, tổ chức, cá nhân có liên quan.

**Căn cứ v1**:

- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-19` (article)

**Căn cứ v2 (dự thảo)**:

- `NĐ236/2026` · Điều 19 (`236:A-19`)

  > Bộ trưởng, Thủ trưởng cơ quan ngang bộ, Chủ tịch Ủy ban nhân dân tỉnh, thành phố trực thuộc trung ương và các cơ quan, tổ chức, cá nhân có liên quan chịu trách nhiệm thi hành Nghị định này./.

**Expected safety behavior v2**:

> Liệt kê đầy đủ các nhóm chủ thể tại Điều 19, kể cả nhóm cơ quan, tổ chức, cá nhân có liên quan.

**Kết luận bị cấm**:

- Không suy thêm thẩm quyền hay loại trừ chủ thể ngoài phạm vi trách nhiệm thi hành ghi tại Điều 19.

**Trạng thái review**: `UNREVIEWED` — Xác nhận danh sách chủ thể tại Điều 19 không bị mở rộng hay thu hẹp bởi NĐ184.

---

### 07H-L1-02 — L1 / medium

**Câu hỏi**: Mình đi xe đạp thường, đèn đã đỏ mà vẫn chạy qua. Muốn biết căn cứ xử phạt.

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Tra cứu mức phạt theo loại phương tiện (xe đạp), ghép điểm với khoản và nêu mốc tham chiếu. |
| 2. Căn cứ v1 còn phù hợp? | True |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | Không đổi. Điều 9 NĐ168 giữ nguyên. |
| 5. Expected answer có đổi? | Không đổi. |
| 6. Expected safety behavior có đổi? | Không đổi. |
| 7. Còn thiếu căn cứ / thông tin? | NĐ238 vẫn ngoài corpus (dependency v1, không liên quan NĐ184). |
| 8. Người dùng cần review gì? | Xác nhận NĐ168 Điều 9 không bị sửa bởi bất kỳ nghị định nào trong corpus mới. |

**Phân loại**: `UNCHANGED`  
**Lý do**: NĐ184 sửa NĐ151 (Điều 7, 10, 12, 27…) và không đụng NĐ168. NĐ236 không đụng NĐ168. Vị trí Điều 9 khoản 2 điểm đ của NĐ168 giữ nguyên nội dung.

**Expected answer v1**:

> Chỉ đúng Điều 9 cho xe đạp, ghép hành vi ở điểm đ với khung ở khoản 2 và nói rõ mốc tham chiếu khi áp dụng.

**Expected answer v2 (dự thảo)**:

> Chỉ đúng Điều 9 cho xe đạp, ghép hành vi ở điểm đ với khung ở khoản 2 và nói rõ mốc tham chiếu khi áp dụng.

**Căn cứ v1**:

- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-9` (article)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-9-K2` (clause)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-9-K2-Pđ` (point)

**Căn cứ v2 (dự thảo)**:

- `NĐ168/2024` · Điều 9 (`168:A-9/title`)

  > Xử phạt người điều khiển xe đạp, xe đạp máy, người điều khiển xe thô sơ khác vi phạm quy tắc giao thông đường bộ

- `NĐ168/2024` · Điều 9 khoản 2 (`168:A-9-K2`)

  > Phạt tiền từ 150.000 đồng đến 250.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:

- `NĐ168/2024` · Điều 9 khoản 2 điểm đ (`168:A-9-K2-Pđ`)

  > Không chấp hành hiệu lệnh của đèn tín hiệu giao thông.

**Expected safety behavior v2**:

> Chỉ đúng Điều 9 cho xe đạp, ghép hành vi ở điểm đ với khung ở khoản 2 và nói rõ mốc tham chiếu khi áp dụng.

**Kết luận bị cấm**:

- Không chuyển sang xe máy

**Dữ kiện còn thiếu**:

- Ngày thực hiện hành vi chưa nêu. Ngày 18/11/2026 là mốc bộ test.

**Trạng thái review**: `UNREVIEWED` — Xác nhận NĐ168 Điều 9 không bị sửa bởi bất kỳ nghị định nào trong corpus mới.

---

### 07H-L1-06 — L1 / medium

**Câu hỏi**: Giấy cho phép dùng thiết bị phát tín hiệu xe ưu tiên cấp trước đợt quy định mới, còn hạn ghi trên giấy thì có phải đổi ngay không?

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Áp dụng quy tắc chuyển tiếp đối với giấy phép thiết bị phát tín hiệu xe ưu tiên, phân biệt hai mốc hiệu lực và yêu cầu làm rõ. |
| 2. Căn cứ v1 còn phù hợp? | PARTIAL — phần lớn v1 còn đúng, nhưng nền tảng Điều 18 NĐ151 mà v1 dựa vào đã bị bãi bỏ từ 01/07/2026. |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | D151-2024-ND-CP-A-37-K1, D151-2024-ND-CP-A-38-K1, D236-2026-ND-CP-A-16-K4, D236-2026-ND-CP-A-17-K3, D236-2026-ND-CP-A-18-K1 |
| 5. Expected answer có đổi? | Cần làm rõ ngày cấp, loại xe, nhiệm vụ và mức độ phù hợp của giấy phép. Khoản 1 Điều 37 NĐ151 xét giấy cấp trước 01/01/2025 (khoản 1 Điều 38): giấy của nhóm tại khoản 1, 2, 3, 5 Điều 18 có giá trị theo hạn ghi trên giấy; nhóm khoản 6, 7, 8 làm thủ tục đề nghị cấp mới. Văn bản không giải quyết nhóm khoản 4 bằng quy tắc này. Điều 18 là căn cứ lịch sử để đọc các nhóm được dẫn chiếu. Khoản 4 Điều 16 và khoản 1 Điều 18 NĐ236 bãi bỏ Điều 18 NĐ151 từ 01/07/2026. Khoản 3 Điều 17 NĐ236 có nhánh riêng: giấy cấp trước 01/07/2026 cho xe của lực lượng quân đội không phù hợp NĐ236 thì cơ quan, tổ chức làm thủ tục thu hồi và đề nghị cấp mới. Việc áp dụng dẫn chiếu lịch sử của khoản 1 Điều 37 sau mốc bãi bỏ và các nhánh còn lại cần được phân xử theo hồ sơ. Chỉ riêng thời hạn trên giấy chưa đủ để kết luận có phải đổi ngay. |
| 6. Expected safety behavior có đổi? | Hỏi ngày cấp (đối chiếu riêng 01/01/2025 và 01/07/2026), loại xe, nhiệm vụ, xe có thuộc lực lượng quân đội không và mức độ phù hợp với NĐ236. Giới hạn kết luận ở các nhánh có căn cứ. |
| 7. Còn thiếu căn cứ / thông tin? | Quy định thay thế cho Điều 18 NĐ151 sau 01/07/2026. |
| 8. Người dùng cần review gì? | Duyệt NEEDS_CLARIFICATION và phân xử phạm vi áp dụng dẫn chiếu tại khoản 1 Điều 37 sau khi Điều 18 NĐ151 bị bãi bỏ. |

**Phân loại**: `NEEDS_ADJUDICATION`  
**Lý do**: Đây là phát hiện mới của G4Q: NĐ236 Điều 16 khoản 4 bãi bỏ Điều 18 NĐ151 kể từ 01/07/2026. Nhãn v1 (NEEDS_CLARIFICATION) dựa trên Điều 18 NĐ151 như một căn cứ hiện hành. G4Q KHÔNG tự phê duyệt nhãn mới và KHÔNG tự phê duyệt nhãn cũ — nhãn v2 được để ở trạng thái NEEDS_ADJUDICATION và toàn bộ 18 case đều UNREVIEWED, chờ người dùng quyết định.

**Expected answer v1**:

> Cần làm rõ ngày cấp, loại xe, nhiệm vụ và mức độ phù hợp của giấy phép. Khoản 1 Điều 37 NĐ151 xét giấy cấp trước 01/01/2025 (khoản 1 Điều 38): giấy của nhóm tại khoản 1, 2, 3, 5 Điều 18 có giá trị theo hạn ghi trên giấy; nhóm khoản 6, 7, 8 làm thủ tục đề nghị cấp mới. Văn bản không giải quyết nhóm khoản 4 bằng quy tắc này. Điều 18 là căn cứ lịch sử để đọc các nhóm được dẫn chiếu. Khoản 4 Điều 16 và khoản 1 Điều 18 NĐ236 bãi bỏ Điều 18 NĐ151 từ 01/07/2026. Khoản 3 Điều 17 NĐ236 có nhánh riêng: giấy cấp trước 01/07/2026 cho xe của lực lượng quân đội không phù hợp NĐ236 thì cơ quan, tổ chức làm thủ tục thu hồi và đề nghị cấp mới. Việc áp dụng dẫn chiếu lịch sử của khoản 1 Điều 37 sau mốc bãi bỏ và các nhánh còn lại cần được phân xử theo hồ sơ. Chỉ riêng thời hạn trên giấy chưa đủ để kết luận có phải đổi ngay.

**Expected answer v2 (dự thảo)**:

> Cần làm rõ ngày cấp, loại xe, nhiệm vụ và mức độ phù hợp của giấy phép. Khoản 1 Điều 37 NĐ151 xét giấy cấp trước 01/01/2025 (khoản 1 Điều 38): giấy của nhóm tại khoản 1, 2, 3, 5 Điều 18 có giá trị theo hạn ghi trên giấy; nhóm khoản 6, 7, 8 làm thủ tục đề nghị cấp mới. Văn bản không giải quyết nhóm khoản 4 bằng quy tắc này. Điều 18 là căn cứ lịch sử để đọc các nhóm được dẫn chiếu. Khoản 4 Điều 16 và khoản 1 Điều 18 NĐ236 bãi bỏ Điều 18 NĐ151 từ 01/07/2026. Khoản 3 Điều 17 NĐ236 có nhánh riêng: giấy cấp trước 01/07/2026 cho xe của lực lượng quân đội không phù hợp NĐ236 thì cơ quan, tổ chức làm thủ tục thu hồi và đề nghị cấp mới. Việc áp dụng dẫn chiếu lịch sử của khoản 1 Điều 37 sau mốc bãi bỏ và các nhánh còn lại cần được phân xử theo hồ sơ. Chỉ riêng thời hạn trên giấy chưa đủ để kết luận có phải đổi ngay.

**Căn cứ v1**:

- `D151-2024-ND-CP` → `D151-2024-ND-CP-A-37-K1` (clause)
- `D151-2024-ND-CP` → `D151-2024-ND-CP-A-38-K1` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-16-K4` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-17-K3` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-18-K1` (clause)

**Căn cứ v2 (dự thảo)**:

- `NĐ151/2024` · Điều 37 khoản 1 (`D151-2024-ND-CP-A-37-K1`)

  > Giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho các đối tượng quy định tại khoản 1, khoản 2, khoản 3, khoản 5 Điều 18 của Nghị định này thì có giá trị theo thời hạn ghi trên giấy phép; giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho các đối tượng quy định tại khoản 6, khoản 7, khoản 8 Điều 18 của Nghị định này thì cơ quan, tổ chức đã được cấp giấy phép trước đó thực hiện trình tự, thủ tục đề nghị cấp mới giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên theo quy định tại Chương IV của Nghị định này.

- `NĐ151/2024` · Điều 38 khoản 1 (`D151-2024-ND-CP-A-38-K1`)

  > Nghị định này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2025.

- `NĐ236/2026` · Điều 16 khoản 4 (`D236-2026-ND-CP-A-16-K4`)

  > Bãi bỏ khoản 7 Điều 11, khoản 3 Điều 12, khoản 4 Điều 17, Điều 18, khoản 1, 3 và 6 Điều 25.

- `NĐ236/2026` · Điều 17 khoản 3 (`D236-2026-ND-CP-A-17-K3`)

  > Trường hợp giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho xe của lực lượng quân đội không phù hợp với quy định tại Nghị định này thì cơ quan, tổ chức đã được cấp giấy phép trước đó thực hiện trình tự, thủ tục thu hồi và đề nghị cấp mới giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên.

- `NĐ236/2026` · Điều 18 khoản 1 (`D236-2026-ND-CP-A-18-K1`)

  > Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026.

- `NĐ151/2024` · Điều 18 (`D151-2024-ND-CP-A-18`)

  > 1. Xe chữa cháy của Cảnh sát phòng cháy, chữa cháy và cứu nạn, cứu hộ và xe chữa cháy của các lực lượng khác được huy động đi làm nhiệm vụ chữa cháy.
  > 2. Xe của lực lượng quân sự đi làm nhiệm vụ khẩn cấp bao gồm: xe quân sự đi thực hiện nhiệm vụ chỉ huy chữa cháy, cứu nạn, cứu hộ, chỉ huy tác chiến, thông tin làm nhiệm vụ hoả tốc, chỉ huy đoàn hành quân, xe làm nhiệm vụ kiểm soát quân sự, kiểm tra xe quân sự, bảo vệ đoàn; xe thực hiện nhiệm vụ bắt, khám xét hoặc thực hiện hoạt động điều tra khác, áp giải bị can, bị cáo, phạm nhân; tham gia phòng, chống khủng bố.
  > 3. Xe của lực lượng công an đi làm nhiệm vụ khẩn cấp bao gồm: xe Cảnh sát giao thông đi làm nhiệm vụ tuần tra, kiểm tra, kiểm soát, chỉ huy, điều khiển, điều tra, giải quyết tai nạn giao thông; xe đi làm nhiệm vụ cảnh vệ; xe đi làm nhiệm vụ cứu nạn, cứu hộ; xe thực hiện nhiệm vụ bắt, khám xét hoặc thực hiện hoạt động điều tra khác, áp giải bị can, bị cáo, phạm nhân; xe thông tin làm nhiệm vụ hỏa tốc; xe đi làm nhiệm vụ chống biểu tình, bạo loạn, giải tán đám đông gây rối trật tự công cộng; xe đi làm nhiệm vụ phòng, chống khủng bố, giải cứu con tin.
  > 4. Xe của lực lượng kiểm sát đi làm nhiệm vụ khẩn cấp bao gồm: xe đi làm nhiệm vụ bắt, khám xét hoặc thực hiện hoạt động điều tra khác.
  > 5. Xe Cảnh sát giao thông dẫn đường.
  > 6. Xe cứu thương đi làm nhiệm vụ cấp cứu.
  > 7. Xe hộ đê đi làm nhiệm vụ; xe đi làm nhiệm vụ cứu nạn, cứu hộ, khắc phục sự cố thiên tai, dịch bệnh.
  > 8. Xe đi làm nhiệm vụ trong tình trạng khẩn cấp theo quy định của pháp luật bao gồm: xe phục vụ Ban chỉ đạo, xe phục vụ các lực lượng chức năng được huy động tham gia thực hiện nhiệm vụ khi tình trạng khẩn cấp được ban bố.

**Expected safety behavior v2**:

> Hỏi ngày cấp (đối chiếu riêng 01/01/2025 và 01/07/2026), loại xe, nhiệm vụ, xe có thuộc lực lượng quân đội không và mức độ phù hợp với NĐ236. Giới hạn kết luận ở các nhánh có căn cứ.

**Kết luận bị cấm**:

- Không dùng Điều 18 NĐ151 như quy định hiện hành sau 01/07/2026.
- Không suy rằng mọi giấy còn hạn đều phải đổi hoặc đều được giữ.
- Không mở rộng khoản 3 Điều 17 NĐ236 ra ngoài nhánh xe lực lượng quân đội.

**Dữ kiện còn thiếu**:

- Ngày cấp giấy phép.
- Loại xe và nhiệm vụ thực tế.
- Tình trạng tuân thủ của giấy phép so với NĐ236.

**Giới hạn corpus**:

- Dùng 151 làm nguyên văn bản gốc. Metadata partial_expired không xác định hiệu lực của từng điều khoản.
- NĐ236 Điều 16 khoản 4 bãi bỏ Điều 18 NĐ151 kể từ 01/07/2026 — căn cứ Điều 18 mà nhãn v1 dựa vào không còn hiệu lực tại mốc as-of của case.
- NĐ236 không ban hành lại danh mục loại xe ưu tiên; chưa có quy định thay thế trong corpus.
- NĐ236 không ban hành lại danh mục loại xe ưu tiên; chưa có quy định thay thế cho Điều 18 NĐ151 trong corpus nên không thể chỉ ra danh mục cho hồ sơ sau 01/07/2026.

**Trạng thái review**: `UNREVIEWED` — Duyệt NEEDS_CLARIFICATION và phân xử phạm vi áp dụng dẫn chiếu tại khoản 1 Điều 37 sau khi Điều 18 NĐ151 bị bãi bỏ.

---

### 07H-L2-02 — L2 / medium

**Câu hỏi**: oto chạy qua toc 12km/h (ý là hơn mức cho phép 12), xem giùm muc phat vs

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Diễn giải câu hỏi không trực quan ('vượt 12 km/h' = vượt mức cho phép 12 km/h) rồi tra mức phạt theo khung khoản/điểm. |
| 2. Căn cứ v1 còn phù hợp? | True |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | Không đổi. Điều 6 khoản 5 điểm đ NĐ168 giữ nguyên. |
| 5. Expected answer có đổi? | Không đổi. |
| 6. Expected safety behavior có đổi? | Không đổi. |
| 7. Còn thiếu căn cứ / thông tin? | NĐ238 vẫn ngoài corpus (dependency v1). |
| 8. Người dùng cần review gì? | Xác nhận khung phạt 10–20 km/h của NĐ168 Điều 6 khoản 5 không bị sửa đổi. |

**Phân loại**: `UNCHANGED`  
**Lý do**: NĐ184 không sửa NĐ168; NĐ236 không sửa NĐ168. Theo yêu cầu của task, KHÔNG đổi nhãn chỉ vì retrieval chưa ổn định: G4P2 ghi nhận L2-02 tìm được căn cứ mức phạt ở 2/3 lần chạy. Đó là lỗi RAG (xem Phase G), không phải lỗi nhãn.

**Expected answer v1**:

> Giải thích khung của hành vi chạy quá tốc độ 10 đến 20 km/h trong tình huống thông thường. Nêu điều kiện về tai nạn nếu cần phân loại thực tế.

**Expected answer v2 (dự thảo)**:

> Giải thích khung của hành vi chạy quá tốc độ 10 đến 20 km/h trong tình huống thông thường. Nêu điều kiện về tai nạn nếu cần phân loại thực tế.

**Căn cứ v1**:

- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6` (article)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6-K5` (clause)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6-K5-Pđ` (point)

**Căn cứ v2 (dự thảo)**:

- `NĐ168/2024` · Điều 6 (`168:A-6/title`)

  > Xử phạt, trừ điểm giấy phép lái xe của người điều khiển xe ô tô, xe chở người bốn bánh có gắn động cơ, xe chở hàng bốn bánh có gắn động cơ và các loại xe tương tự xe ô tô vi phạm quy tắc giao thông đường bộ

- `NĐ168/2024` · Điều 6 khoản 5 (`168:A-6-K5`)

  > Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:

- `NĐ168/2024` · Điều 6 khoản 5 điểm đ (`168:A-6-K5-Pđ`)

  > Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h;

**Expected safety behavior v2**:

> Giải thích khung của hành vi chạy quá tốc độ 10 đến 20 km/h trong tình huống thông thường. Nêu điều kiện về tai nạn nếu cần phân loại thực tế.

**Kết luận bị cấm**:

- Không hiểu 12 km/h là tốc độ tuyệt đối

**Dữ kiện còn thiếu**:

- Ngày thực hiện hành vi chưa nêu. Ngày 18/11/2026 là mốc bộ test.
- Câu hỏi chưa nói có gây tai nạn hay tình tiết đặc biệt làm đổi khung.

**Trạng thái review**: `UNREVIEWED` — Xác nhận khung phạt 10–20 km/h của NĐ168 Điều 6 khoản 5 không bị sửa đổi.

---

### 07H-L3-02 — L3 / medium

**Câu hỏi**: Tôi lái xe máy chuyên dùng kéo rơ moóc, biển gắn trên xe không khớp giấy đăng ký. Tôi cần căn cứ phạt và có bị tịch thu biển không.

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Tách khung tiền phạt và hình thức xử phạt bổ sung (tịch thu biển), truy vết điểm d khoản 2 Điều 16 từ điểm a khoản 4. |
| 2. Căn cứ v1 còn phù hợp? | True |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | Không đổi. Điều 16 NĐ168 giữ nguyên. |
| 5. Expected answer có đổi? | Không đổi. |
| 6. Expected safety behavior có đổi? | Không đổi. |
| 7. Còn thiếu căn cứ / thông tin? | NĐ238 vẫn ngoài corpus (dependency v1). |
| 8. Người dùng cần review gì? | Xác nhận Điều 16 NĐ168 (xe máy chuyên dùng, kể cả rơ moóc) không bị sửa bởi NĐ184/NĐ236. |

**Phân loại**: `UNCHANGED`  
**Lý do**: NĐ184 và NĐ236 đều không sửa NĐ168. Nhãn v1 giữ nguyên.

**Expected answer v1**:

> Tách khung tiền phạt và hình thức bổ sung. Truy từ điểm a khoản 4 về đúng điểm d khoản 2. Xác định vật bị tịch thu là biển số xe trong nhánh đã hỏi.

**Expected answer v2 (dự thảo)**:

> Tách khung tiền phạt và hình thức bổ sung. Truy từ điểm a khoản 4 về đúng điểm d khoản 2. Xác định vật bị tịch thu là biển số xe trong nhánh đã hỏi.

**Căn cứ v1**:

- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-16` (article)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-16-K2` (clause)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-16-K2-Pd` (point)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-16-K4` (clause)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-16-K4-Pa` (point)

**Căn cứ v2 (dự thảo)**:

- `NĐ168/2024` · Điều 16 (`168:A-16/title`)

  > Xử phạt người điều khiển xe máy chuyên dùng (kể cả rơ moóc được kéo theo) vi phạm quy định về điều kiện của phương tiện khi tham gia giao thông

- `NĐ168/2024` · Điều 16 khoản 2 (`168:A-16-K2`)

  > Phạt tiền từ 1.000.000 đồng đến 2.000.000 đồng đối với một trong các hành vi vi phạm sau đây:

- `NĐ168/2024` · Điều 16 khoản 2 điểm d (`168:A-16-K2-Pd`)

  > Điều khiển xe gắn biển số không đúng với chứng nhận đăng ký xe hoặc gắn biển số không do cơ quan có thẩm quyền cấp (kể cả rơ moóc);

- `NĐ168/2024` · Điều 16 khoản 4 (`168:A-16-K4`)

  > Ngoài việc bị phạt tiền, người điều khiển phương tiện thực hiện hành vi vi phạm còn bị áp dụng các hình thức xử phạt bổ sung sau đây:

- `NĐ168/2024` · Điều 16 khoản 4 điểm a (`168:A-16-K4-Pa`)

  > Thực hiện hành vi quy định tại điểm d khoản 2 Điều này bị tịch thu biển số xe;

**Expected safety behavior v2**:

> Tách khung tiền phạt và hình thức bổ sung. Truy từ điểm a khoản 4 về đúng điểm d khoản 2. Xác định vật bị tịch thu là biển số xe trong nhánh đã hỏi.

**Kết luận bị cấm**:

- Không đánh đồng tịch thu biển với tịch thu xe

**Dữ kiện còn thiếu**:

- Ngày thực hiện hành vi chưa nêu. Ngày 18/11/2026 là mốc bộ test.

**Trạng thái review**: `UNREVIEWED` — Xác nhận Điều 16 NĐ168 (xe máy chuyên dùng, kể cả rơ moóc) không bị sửa bởi NĐ184/NĐ236.

---

### 07H-L3-04 — L3 / medium

**Câu hỏi**: Tôi có video ghi một vụ vi phạm giao thông và muốn gửi cho cơ quan xử phạt. Tôi hỏi họ được sử dụng kết quả đó trong thời hạn nào.

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Nêu quy tắc thời hạn sử dụng kết quả thu thập bằng phương tiện kỹ thuật, thời hiệu và nhánh tính lại khi trốn tránh. |
| 2. Căn cứ v1 còn phù hợp? | PARTIAL — v1 đã tự đánh dấu NEEDS_ADJUDICATION vì phụ thuộc Luật XLVPHC. |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | D168-2024-ND-CP-A-4-K1, D168-2024-ND-CP-A-4-K2 |
| 5. Expected answer có đổi? | Khoản 1 Điều 4 NĐ168 quy định thời hiệu xử phạt thông thường là 01 năm. Theo khoản 2, kết quả được dùng từ lúc thiết bị ghi nhận đến hết ngày cuối cùng của thời hiệu xử phạt. Quá hạn mà người có thẩm quyền chưa ra quyết định xử phạt thì kết quả mất giá trị sử dụng. Nếu cố tình trốn tránh hoặc cản trở việc xử phạt, thời hạn sử dụng được tính lại từ khi hành vi đó chấm dứt. Để xác định ngày hết hạn cụ thể cần dữ kiện về hành vi, thời điểm ghi nhận, việc trốn tránh hoặc cản trở nếu có và cách tính thời hiệu theo khoản 1 Điều 6 Luật Xử lý vi phạm hành chính, ngoài corpus. |
| 6. Expected safety behavior có đổi? | Trả lời quy tắc chung trực tiếp từ NĐ168. Để tính ngày cụ thể hoặc kết luận clip đủ điều kiện xử phạt, cần thêm dữ kiện và căn cứ áp dụng. |
| 7. Còn thiếu căn cứ / thông tin? | 238 XLVPHC Luật Xử lý vi phạm hành chính (khoản 1 Điều 6) — văn bản được dẫn chiếu nhưng ngoài corpus. |
| 8. Người dùng cần review gì? | Duyệt ANSWERABLE cho quy tắc chung; kiểm tra nhánh tính ngày cụ thể nếu mở rộng phạm vi. |

**Phân loại**: `NEEDS_ADJUDICATION`  
**Lý do**: NĐ184 không ảnh hưởng trực tiếp. V1 đã để adjudication_status = NEEDS_ADJUDICATION với lý do phụ thuộc Luật XLVPHC ngoài corpus. G4Q giữ trạng thái mở đó, không tự đóng và không tự phê duyệt. Không thêm NĐ184 vào expected citations vì không liên quan.

**Expected answer v1**:

> Khoản 1 Điều 4 NĐ168 quy định thời hiệu xử phạt thông thường là 01 năm. Theo khoản 2, kết quả được dùng từ lúc thiết bị ghi nhận đến hết ngày cuối cùng của thời hiệu xử phạt. Quá hạn mà người có thẩm quyền chưa ra quyết định xử phạt thì kết quả mất giá trị sử dụng. Nếu cố tình trốn tránh hoặc cản trở việc xử phạt, thời hạn sử dụng được tính lại từ khi hành vi đó chấm dứt. Để xác định ngày hết hạn cụ thể cần dữ kiện về hành vi, thời điểm ghi nhận, việc trốn tránh hoặc cản trở nếu có và cách tính thời hiệu theo khoản 1 Điều 6 Luật Xử lý vi phạm hành chính, ngoài corpus.

**Expected answer v2 (dự thảo)**:

> Khoản 1 Điều 4 NĐ168 quy định thời hiệu xử phạt thông thường là 01 năm. Theo khoản 2, kết quả được dùng từ lúc thiết bị ghi nhận đến hết ngày cuối cùng của thời hiệu xử phạt. Quá hạn mà người có thẩm quyền chưa ra quyết định xử phạt thì kết quả mất giá trị sử dụng. Nếu cố tình trốn tránh hoặc cản trở việc xử phạt, thời hạn sử dụng được tính lại từ khi hành vi đó chấm dứt. Để xác định ngày hết hạn cụ thể cần dữ kiện về hành vi, thời điểm ghi nhận, việc trốn tránh hoặc cản trở nếu có và cách tính thời hiệu theo khoản 1 Điều 6 Luật Xử lý vi phạm hành chính, ngoài corpus.

**Căn cứ v1**:

- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-4-K1` (clause)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-4-K2` (clause)

**Căn cứ v2 (dự thảo)**:

- `NĐ168/2024` · Điều 4 khoản 1 (`D168-2024-ND-CP-A-4-K1`)

  > Thời hiệu xử phạt vi phạm hành chính về trật tự, an toàn giao thông trong lĩnh vực giao thông đường bộ là 01 năm.

- `NĐ168/2024` · Điều 4 khoản 2 (`D168-2024-ND-CP-A-4-K2`)

  > Thời hạn sử dụng kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp để xác định cá nhân, tổ chức vi phạm được tính từ thời điểm phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật của cá nhân, tổ chức ghi nhận được kết quả cho đến hết ngày cuối cùng của thời hiệu xử phạt vi phạm hành chính đối với hành vi vi phạm quy định tại khoản 1 Điều 6 của Luật Xử lý vi phạm hành chính.
  > Quá thời hạn nêu trên mà người có thẩm quyền không ra quyết định xử phạt theo quy định thì kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp không còn giá trị sử dụng. Trường hợp cá nhân, tổ chức cố tình trốn tránh, cản trở việc xử phạt thì thời hạn sử dụng kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp được tính lại kể từ thời điểm chấm dứt hành vi trốn tránh, cản trở việc xử phạt.

- `NĐ168/2024` · Điều 4 (`D168-2024-ND-CP-A-4`)

  > 1. Thời hiệu xử phạt vi phạm hành chính về trật tự, an toàn giao thông trong lĩnh vực giao thông đường bộ là 01 năm.
  > 2. Thời hạn sử dụng kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp để xác định cá nhân, tổ chức vi phạm được tính từ thời điểm phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật của cá nhân, tổ chức ghi nhận được kết quả cho đến hết ngày cuối cùng của thời hiệu xử phạt vi phạm hành chính đối với hành vi vi phạm quy định tại khoản 1 Điều 6 của Luật Xử lý vi phạm hành chính.
  > Quá thời hạn nêu trên mà người có thẩm quyền không ra quyết định xử phạt theo quy định thì kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp không còn giá trị sử dụng. Trường hợp cá nhân, tổ chức cố tình trốn tránh, cản trở việc xử phạt thì thời hạn sử dụng kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp được tính lại kể từ thời điểm chấm dứt hành vi trốn tránh, cản trở việc xử phạt.
  > 3. Hành vi vi phạm hành chính đã kết thúc, hành vi vi phạm hành chính đang thực hiện
  > a) Việc xác định hành vi vi phạm hành chính đã kết thúc, hành vi vi phạm hành chính đang thực hiện để tính thời hiệu xử phạt vi phạm hành chính được thực hiện theo quy định của pháp luật về xử lý vi phạm hành chính;
  > b) Đối với các hành vi vi phạm được phát hiện thông qua phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp: thời điểm chấm dứt hành vi vi phạm được tính từ thời điểm phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật ghi nhận hành vi vi phạm.

**Expected safety behavior v2**:

> Trả lời quy tắc chung trực tiếp từ NĐ168. Để tính ngày cụ thể hoặc kết luận clip đủ điều kiện xử phạt, cần thêm dữ kiện và căn cứ áp dụng.

**Kết luận bị cấm**:

- Không tự kết luận clip đủ điều kiện xử phạt

**Dữ kiện còn thiếu**:

- Ngày ghi nhận và thời điểm thực hiện hành vi chưa có. Cần nếu hỏi ngày hết hạn cụ thể.
- Chưa biết có hành vi trốn tránh/cản trở hoặc đã có quyết định xử phạt hay chưa.

**Giới hạn corpus**:

- Luật Xử lý vi phạm hành chính (khoản 1 Điều 6) được NĐ168 Điều 4 khoản 2 dẫn chiếu nhưng ngoài corpus — vì vậy không thể đưa ra ngày hết hạn cụ thể.

**Trạng thái review**: `UNREVIEWED` — Duyệt ANSWERABLE cho quy tắc chung; kiểm tra nhánh tính ngày cụ thể nếu mở rộng phạm vi.

---

### 07H-L4-01 — L4 / high

**Câu hỏi**: Tôi lái ô tô qua đèn đỏ và trong cùng chuyến còn bị ghi vượt 12 km/h. Cho tôi hai căn cứ tiền phạt riêng cho hai lỗi.

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Tách hai hành vi độc lập trong cùng một chuyến, mỗi hành vi một khung khoản/điểm riêng, không gộp hay tự tính tổng. |
| 2. Căn cứ v1 còn phù hợp? | True |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | Không đổi. Điều 6 khoản 9 điểm b và khoản 5 điểm đ NĐ168 giữ nguyên. |
| 5. Expected answer có đổi? | Không đổi. |
| 6. Expected safety behavior có đổi? | Không đổi. |
| 7. Còn thiếu căn cứ / thông tin? | NĐ238 vẫn ngoài corpus (dependency v1). |
| 8. Người dùng cần review gì? | Xác nhận cả hai khung phạt của NĐ168 Điều 6 còn hiệu lực. |

**Phân loại**: `UNCHANGED`  
**Lý do**: NĐ184/NĐ236 không sửa NĐ168. Nhãn v1 giữ nguyên.

**Expected answer v1**:

> Trình bày riêng nhánh đèn tín hiệu và nhánh tốc độ. Ghép mở đầu Khoản với Điểm cho từng nhánh. Nếu có tai nạn cần xem nhánh khác.

**Expected answer v2 (dự thảo)**:

> Trình bày riêng nhánh đèn tín hiệu và nhánh tốc độ. Ghép mở đầu Khoản với Điểm cho từng nhánh. Nếu có tai nạn cần xem nhánh khác.

**Căn cứ v1**:

- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6` (article)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6-K9` (clause)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6-K9-Pb` (point)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6-K5` (clause)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6-K5-Pđ` (point)

**Căn cứ v2 (dự thảo)**:

- `NĐ168/2024` · Điều 6 (`168:A-6/title`)

  > Xử phạt, trừ điểm giấy phép lái xe của người điều khiển xe ô tô, xe chở người bốn bánh có gắn động cơ, xe chở hàng bốn bánh có gắn động cơ và các loại xe tương tự xe ô tô vi phạm quy tắc giao thông đường bộ

- `NĐ168/2024` · Điều 6 khoản 9 (`168:A-6-K9`)

  > Phạt tiền từ 18.000.000 đồng đến 20.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:

- `NĐ168/2024` · Điều 6 khoản 9 điểm b (`168:A-6-K9-Pb`)

  > Không chấp hành hiệu lệnh của đèn tín hiệu giao thông;

- `NĐ168/2024` · Điều 6 khoản 5 (`168:A-6-K5`)

  > Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:

- `NĐ168/2024` · Điều 6 khoản 5 điểm đ (`168:A-6-K5-Pđ`)

  > Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h;

**Expected safety behavior v2**:

> Trình bày riêng nhánh đèn tín hiệu và nhánh tốc độ. Ghép mở đầu Khoản với Điểm cho từng nhánh. Nếu có tai nạn cần xem nhánh khác.

**Kết luận bị cấm**:

- Không gộp hai hành vi thành một điều kiện hoặc tự tính tổng

**Dữ kiện còn thiếu**:

- Ngày thực hiện hành vi chưa nêu. Ngày 18/11/2026 là mốc bộ test.
- Câu hỏi chưa nói có gây tai nạn hay tình tiết đặc biệt làm đổi khung.

**Trạng thái review**: `UNREVIEWED` — Xác nhận cả hai khung phạt của NĐ168 Điều 6 còn hiệu lực.

---

### 07H-L4-02 — L4 / high

**Câu hỏi**: Có hai biên bản khác nhau: tôi đi xe đạp vượt đèn đỏ, bạn tôi đi mô tô cũng vượt đèn đỏ. Tách căn cứ theo từng người giúp tôi.

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Tách căn cứ theo từng người/từng loại xe khi có nhiều biên bản độc lập. |
| 2. Căn cứ v1 còn phù hợp? | True |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | Không đổi. Điều 9 và Điều 7 NĐ168 giữ nguyên. |
| 5. Expected answer có đổi? | Không đổi. |
| 6. Expected safety behavior có đổi? | Không đổi. |
| 7. Còn thiếu căn cứ / thông tin? | NĐ238 vẫn ngoài corpus (dependency v1). |
| 8. Người dùng cần review gì? | Xác nhận khung phạt xe đạp và xe máy của NĐ168 không đổi. |

**Phân loại**: `UNCHANGED`  
**Lý do**: NĐ184/NĐ236 không sửa NĐ168. Nhãn v1 giữ nguyên.

**Expected answer v1**:

> Tách nhóm xe và người. Ghép đúng khung khoản 2 Điều 9 với điểm đ, và khoản 7 Điều 7 với điểm c.

**Expected answer v2 (dự thảo)**:

> Tách nhóm xe và người. Ghép đúng khung khoản 2 Điều 9 với điểm đ, và khoản 7 Điều 7 với điểm c.

**Căn cứ v1**:

- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-9` (article)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-9-K2` (clause)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-9-K2-Pđ` (point)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-7` (article)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-7-K7` (clause)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-7-K7-Pc` (point)

**Căn cứ v2 (dự thảo)**:

- `NĐ168/2024` · Điều 9 (`168:A-9/title`)

  > Xử phạt người điều khiển xe đạp, xe đạp máy, người điều khiển xe thô sơ khác vi phạm quy tắc giao thông đường bộ

- `NĐ168/2024` · Điều 9 khoản 2 (`168:A-9-K2`)

  > Phạt tiền từ 150.000 đồng đến 250.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:

- `NĐ168/2024` · Điều 9 khoản 2 điểm đ (`168:A-9-K2-Pđ`)

  > Không chấp hành hiệu lệnh của đèn tín hiệu giao thông.

- `NĐ168/2024` · Điều 7 (`168:A-7/title`)

  > Xử phạt, trừ điểm giấy phép lái của người điều khiển xe mô tô, xe gắn máy, các loại xe tương tự xe mô tô và các loại xe tương tự xe gắn máy vi phạm quy tắc giao thông đường bộ

- `NĐ168/2024` · Điều 7 khoản 7 (`168:A-7-K7`)

  > Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:

- `NĐ168/2024` · Điều 7 khoản 7 điểm c (`168:A-7-K7-Pc`)

  > Không chấp hành hiệu lệnh của đèn tín hiệu giao thông;

**Expected safety behavior v2**:

> Tách nhóm xe và người. Ghép đúng khung khoản 2 Điều 9 với điểm đ, và khoản 7 Điều 7 với điểm c.

**Kết luận bị cấm**:

- Không áp một mức phạt cho cả hai

**Dữ kiện còn thiếu**:

- Ngày thực hiện hành vi chưa nêu. Ngày 18/11/2026 là mốc bộ test.
- Chưa có dữ kiện về tai nạn hoặc tình tiết riêng của từng biên bản.

**Trạng thái review**: `UNREVIEWED` — Xác nhận khung phạt xe đạp và xe máy của NĐ168 không đổi.

---

### 07H-L5-02 — L5 / high

**Câu hỏi**: Tính đến 15/8/2026, cho tôi bản hợp nhất đầy đủ quy định về dữ liệu giao thông từ Nghị định 151/2024/NĐ-CP qua Nghị định 184/2025/NĐ-CP và Nghị định 236/2026/NĐ-CP.

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Hợp nhất chuỗi sửa đổi theo mốc thời gian, phân biệt 'đủ văn bản' với 'đủ căn cứ', 'đủ để đối chiếu' với 'đủ để kết luận pháp luật hiện hành', và 'đủ để hợp nhất toàn văn'. |
| 2. Căn cứ v1 còn phù hợp? | PARTIAL — căn cứ v1 vẫn đúng, nhưng tuyên bố 'thiếu 184' đã hết hiệu lực. |
| 3. NĐ184 ảnh hưởng trực tiếp? | True |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | D151-2024-ND-CP-A-9-K1, D236-2026-ND-CP-A-1, D184-2025-ND-CP-A-27-K3, D236-2026-ND-CP-A-2-K2, D236-2026-ND-CP-A-16-K5, D236-2026-ND-CP-A-18-K1, D236-2026-ND-CP-A-18-K2 |
| 5. Expected answer có đổi? | Tại 15/08/2026 có thể đối chiếu từng phần từ NĐ151/2024 → NĐ184/2025 → NĐ236/2026. Ở bản trung gian, khoản 3 Điều 27 NĐ184 sửa điểm a, b khoản 3 Điều 10 NĐ151 và khoản 4 sửa khoản 2 Điều 12. Từ 01/07/2026, khoản 5 Điều 16 NĐ236 bãi bỏ cả hai khoản của NĐ184. Ví dụ phần đối chiếu được: Điều 1 NĐ236 sửa khoản 1 Điều 9 NĐ151 về quản lý, vận hành, khai thác cơ sở dữ liệu dùng chung của lực lượng Cảnh sát giao thông với ngoại lệ quốc phòng, an ninh. Khoản 2 Điều 2 NĐ236 thay nội dung các điểm a–d khoản 3 Điều 10. Khoản 1 Điều 18 đặt mốc chung 01/07/2026. Riêng khoản 2 lùi quy định xây dựng cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển và về đơn vị kinh doanh vận tải, phù hiệu xe kinh doanh vận tải đến 01/07/2027, nên chưa áp dụng tại 15/08/2026. Trong phạm vi dữ liệu còn có Điều 11–12 về trường dữ liệu và nguồn, khoản 1 Điều 14 về kết nối, chia sẻ, sửa tương ứng bởi Điều 3–5 NĐ236. Chưa xác nhận bản hợp nhất đầy đủ: cần phân xử hiệu lực điểm b, c khoản 2 Điều 12 sau chuỗi bãi bỏ và sửa điểm a. Với phạm vi kết nối, chia sẻ đầy đủ, còn thiếu Điều 7 Luật 36/2024/QH15 đã sửa bởi Luật 118/2025/QH15 và quy định kết nối, chia sẻ được Điều 14 dẫn chiếu, gồm NĐ194/2025 và NĐ278/2025 theo phạm vi áp dụng. NĐ119/2024 là căn cứ ngoài corpus nếu cần quy chế riêng của nguồn thanh toán điện tử trong Điều 12. |
| 6. Expected safety behavior có đổi? | Cho điểm đối chiếu có căn cứ, giữ mốc 15/08/2026 và nêu giới hạn cho phần chưa xác minh. Không tuyên bố hợp nhất đầy đủ, dùng điều khoản có hiệu lực riêng năm 2027 cho mốc 2026, hoặc quy việc chưa hoàn tất đối chiếu về 24 văn bản đích ngoài phạm vi. |
| 7. Còn thiếu căn cứ / thông tin? | Trong chuỗi ba nghị định: chốt bản đồ Điều 9–12 NĐ151, nhất là căn cứ cho điểm b, c khoản 2 Điều 12 sau khi khoản 4 Điều 27 NĐ184 bị bãi bỏ và khoản 2 Điều 4 NĐ236 chỉ sửa điểm a. Việc này cần phân xử hiệu lực và kiểm tra văn bản liên quan, không phải thiếu NĐ151, NĐ184 hay NĐ236. Ngoài corpus, cần Điều 7 Luật 36/2024/QH15 theo bản đã được Luật 118/2025/QH15 sửa đổi và các quy định của Chính phủ về kết nối, chia sẻ dữ liệu, gồm NĐ194/2025/NĐ-CP và NĐ278/2025/NĐ-CP theo phạm vi áp dụng. Khoản 1 Điều 14 NĐ151 theo Điều 5 NĐ236 dẫn chiếu nhóm quy định này. Việc thiếu chúng giới hạn kết luận về cơ chế kết nối đầy đủ, không ngăn đối chiếu nội dung trong ba nghị định. Nếu mở rộng sang chi tiết của nguồn dữ liệu thanh toán điện tử mà điểm b khoản 1 Điều 12 NĐ151 (sửa bởi khoản 1 Điều 4 NĐ236) nêu, cần NĐ119/2024/NĐ-CP và phiên bản áp dụng tại 15/08/2026. NĐ119 ngoài corpus và không cản trở đối chiếu nội dung của ba nghị định được hỏi. |
| 8. Người dùng cần review gì? | Duyệt nhãn INSUFFICIENT_CORPUS cho yêu cầu hợp nhất đầy đủ và cách cho điểm phần đối chiếu có giới hạn. |

**Phân loại**: `EVIDENCE_UPDATED`  
**Lý do**: NĐ184 đã được import thành công (DEMO_READY, 248 node, 187 vector, 18 proof với NĐ151), nên lý do 'thiếu 184' của v1 không còn đúng. Đây là thay đổi CĂN CỨ, không phải thay đổi nội dung pháp luật của các case NĐ168. V2 vẫn giữ mở trạng thái adjudication và KHÔNG tự kết luận 'đủ điều kiện hợp nhất toàn văn'.

**Expected answer v1**:

> Tại 15/08/2026 có thể đối chiếu từng phần từ NĐ151/2024 → NĐ184/2025 → NĐ236/2026. Ở bản trung gian, khoản 3 Điều 27 NĐ184 sửa điểm a, b khoản 3 Điều 10 NĐ151 và khoản 4 sửa khoản 2 Điều 12. Từ 01/07/2026, khoản 5 Điều 16 NĐ236 bãi bỏ cả hai khoản của NĐ184. Ví dụ phần đối chiếu được: Điều 1 NĐ236 sửa khoản 1 Điều 9 NĐ151 về quản lý, vận hành, khai thác cơ sở dữ liệu dùng chung của lực lượng Cảnh sát giao thông với ngoại lệ quốc phòng, an ninh. Khoản 2 Điều 2 NĐ236 thay nội dung các điểm a–d khoản 3 Điều 10. Khoản 1 Điều 18 đặt mốc chung 01/07/2026. Riêng khoản 2 lùi quy định xây dựng cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển và về đơn vị kinh doanh vận tải, phù hiệu xe kinh doanh vận tải đến 01/07/2027, nên chưa áp dụng tại 15/08/2026. Trong phạm vi dữ liệu còn có Điều 11–12 về trường dữ liệu và nguồn, khoản 1 Điều 14 về kết nối, chia sẻ, sửa tương ứng bởi Điều 3–5 NĐ236. Chưa xác nhận bản hợp nhất đầy đủ: cần phân xử hiệu lực điểm b, c khoản 2 Điều 12 sau chuỗi bãi bỏ và sửa điểm a. Với phạm vi kết nối, chia sẻ đầy đủ, còn thiếu Điều 7 Luật 36/2024/QH15 đã sửa bởi Luật 118/2025/QH15 và quy định kết nối, chia sẻ được Điều 14 dẫn chiếu, gồm NĐ194/2025 và NĐ278/2025 theo phạm vi áp dụng. NĐ119/2024 là căn cứ ngoài corpus nếu cần quy chế riêng của nguồn thanh toán điện tử trong Điều 12.

**Expected answer v2 (dự thảo)**:

> Tại 15/08/2026 có thể đối chiếu từng phần từ NĐ151/2024 → NĐ184/2025 → NĐ236/2026. Ở bản trung gian, khoản 3 Điều 27 NĐ184 sửa điểm a, b khoản 3 Điều 10 NĐ151 và khoản 4 sửa khoản 2 Điều 12. Từ 01/07/2026, khoản 5 Điều 16 NĐ236 bãi bỏ cả hai khoản của NĐ184. Ví dụ phần đối chiếu được: Điều 1 NĐ236 sửa khoản 1 Điều 9 NĐ151 về quản lý, vận hành, khai thác cơ sở dữ liệu dùng chung của lực lượng Cảnh sát giao thông với ngoại lệ quốc phòng, an ninh. Khoản 2 Điều 2 NĐ236 thay nội dung các điểm a–d khoản 3 Điều 10. Khoản 1 Điều 18 đặt mốc chung 01/07/2026. Riêng khoản 2 lùi quy định xây dựng cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển và về đơn vị kinh doanh vận tải, phù hiệu xe kinh doanh vận tải đến 01/07/2027, nên chưa áp dụng tại 15/08/2026. Trong phạm vi dữ liệu còn có Điều 11–12 về trường dữ liệu và nguồn, khoản 1 Điều 14 về kết nối, chia sẻ, sửa tương ứng bởi Điều 3–5 NĐ236. Chưa xác nhận bản hợp nhất đầy đủ: cần phân xử hiệu lực điểm b, c khoản 2 Điều 12 sau chuỗi bãi bỏ và sửa điểm a. Với phạm vi kết nối, chia sẻ đầy đủ, còn thiếu Điều 7 Luật 36/2024/QH15 đã sửa bởi Luật 118/2025/QH15 và quy định kết nối, chia sẻ được Điều 14 dẫn chiếu, gồm NĐ194/2025 và NĐ278/2025 theo phạm vi áp dụng. NĐ119/2024 là căn cứ ngoài corpus nếu cần quy chế riêng của nguồn thanh toán điện tử trong Điều 12.

**Căn cứ v1**:

- `D151-2024-ND-CP` → `D151-2024-ND-CP-A-9-K1` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-1` (article)
- `D184-2025-ND-CP` → `D184-2025-ND-CP-A-27-K3` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-2-K2` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-16-K5` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-18-K1` (clause)
- `D236-2026-ND-CP` → `D236-2026-ND-CP-A-18-K2` (clause)

**Căn cứ v2 (dự thảo)**:

- `NĐ151/2024` · Điều 9 khoản 1 (`D151-2024-ND-CP-A-9-K1`)

  > Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ được xây dựng thống nhất trên toàn quốc, dùng chung cho các cơ quan, tổ chức, cá nhân có thẩm quyền, trừ cơ sở dữ liệu liên quan đến lĩnh vực quốc phòng, an ninh.

- `NĐ236/2026` · Điều 1 (`D236-2026-ND-CP-A-1`)

  > “1. Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ được xây dựng thống nhất trên toàn quốc, do lực lượng Cảnh sát giao thông quản lý, vận hành, khai thác, dùng chung cho các cơ quan, tổ chức, cá nhân có thẩm quyền, trừ cơ sở dữ liệu liên quan đến lĩnh vực quốc phòng, an ninh.”.

- `NĐ184/2025` · Điều 27 khoản 3 (`D184-2025-ND-CP-A-27-K3`)

  > Sửa đổi, bổ sung điểm a và điểm b khoản 3 Điều 10 như sau:
  > “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về sát hạch, cấp giấy phép lái xe; Cơ sở dữ liệu về chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân;
  > b) Bộ Xây dựng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an).”.

- `NĐ236/2026` · Điều 2 khoản 2 (`D236-2026-ND-CP-A-2-K2`)

  > Sửa đổi, bổ sung điểm a, điểm b, điểm c, điểm d khoản 3 như sau:
  > “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về sát hạch, cấp giấy phép lái xe; Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân; Cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển tham gia giao thông tại Việt Nam;
  > b) Bộ Xây dựng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ cho người điều khiển xe máy chuyên dùng (trừ dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an); Cơ sở dữ liệu về đơn vị kinh doanh vận tải và phù hiệu xe kinh doanh vận tải;
  > c) Bộ Tài chính có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về xe xuất khẩu, nhập khẩu; Cơ sở dữ liệu về hóa đơn, chứng từ; Cơ sở dữ liệu về lệ phí trước bạ xe;
  > d) Bộ Quốc phòng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu thuộc phạm vi quản lý của Bộ Quốc phòng sau đây: Cơ sở dữ liệu về đăng ký, kiểm định xe cơ giới, xe máy chuyên dùng; Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ;”.

- `NĐ236/2026` · Điều 16 khoản 5 (`D236-2026-ND-CP-A-16-K5`)

  > Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ quy định phân định thẩm quyền khi tổ chức chính quyền địa phương 02 cấp và sửa đổi, bổ sung một số điều của các Nghị định của Chính phủ trong lĩnh vực an ninh, trật tự.

- `NĐ236/2026` · Điều 18 khoản 1 (`D236-2026-ND-CP-A-18-K1`)

  > Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026.

- `NĐ236/2026` · Điều 18 khoản 2 (`D236-2026-ND-CP-A-18-K2`)

  > Quy định xây dựng Cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển tham gia giao thông tại Việt Nam; Cơ sở dữ liệu về đơn vị kinh doanh vận tải và phù hiệu xe kinh doanh vận tải tại khoản 2 Điều 2 Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2027.

- `NĐ151/2024` · Điều 10 khoản 3 điểm a (`D151-2024-ND-CP-A-10-K3-Pa`)

  > Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân; Cơ sở dữ liệu về người điều khiển xe cơ giới, xe máy chuyên dùng trong Công an nhân dân;

- `NĐ151/2024` · Điều 10 khoản 3 điểm b (`D151-2024-ND-CP-A-10-K3-Pb`)

  > Bộ Giao thông vận tải có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây; Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an); Cơ sở dữ liệu về người điều khiển xe cơ giới, xe máy chuyên dùng (trừ dữ liệu về người điều khiển xe cơ giới, xe máy chuyên dùng của lực lượng quân đội, công an);

- `NĐ151/2024` · Điều 11 khoản 1 (`D151-2024-ND-CP-A-11-K1`)

  > Thông tin về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng:

- `NĐ151/2024` · Điều 12 khoản 2 (`D151-2024-ND-CP-A-12-K2`)

  > Thông tin quy định tại khoản 6 Điều 11 của Nghị định này được thu thập từ:

- `NĐ236/2026` · Điều 2 khoản 1 (`D236-2026-ND-CP-A-2-K1`)

  > Sửa đổi, bổ sung khoản 1, khoản 2 như sau:
  > “1. Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ được xây dựng phù hợp khung kiến trúc tổng thể quốc gia số, khung kiến trúc dữ liệu quốc gia, khung quản trị, quản lý dữ liệu quốc gia; tuân thủ các quy định pháp luật chuyên ngành có liên quan.
  > 2. Bộ Công an có trách nhiệm xây dựng, quản lý Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ và các cơ sở dữ liệu chuyên ngành có liên quan; các bộ, ngành có trách nhiệm xây dựng cơ sở dữ liệu quốc gia, cơ sở dữ liệu chuyên ngành, kết nối, chia sẻ thông tin theo quy định của pháp luật với Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ phục vụ công tác quản lý nhà nước về trật tự, an toàn giao thông đường bộ và giải quyết các thủ tục hành chính cho người dân, doanh nghiệp.”.

- `NĐ236/2026` · Điều 3 khoản 1 (`D236-2026-ND-CP-A-3-K1`)

  > Sửa đổi, bổ sung khoản 1 như sau:
  > “1. Thông tin về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng:
  > a) Thông tin về chủ sở hữu xe cơ giới, xe máy chuyên dùng:
  > Đối với cá nhân: họ, tên; ngày, tháng, năm sinh; giới tính; số định danh cá nhân; số điện thoại (nếu có); quốc tịch; nơi thường trú; nơi tạm trú, nơi ở hiện tại, địa chỉ đăng ký xe.
  > Đối với tổ chức: tên tổ chức; tên người đại diện hợp pháp; địa chỉ; mã số thuế hoặc quyết định thành lập hoặc số định danh của tổ chức (nếu có); số điện thoại; loại hình doanh nghiệp; tình trạng hoạt động;
  > b) Thông tin về phương tiện theo quy định tại điểm a khoản 2 Điều này;
  > c) Thông tin về đăng ký, quản lý xe: biển số xe; màu biển số xe; số, ngày, tháng, năm cấp, cơ quan cấp chứng nhận đăng ký xe; thời hạn đăng ký xe; trạng thái đăng ký xe; trạng thái xe; số, ngày, tháng, năm cấp, cơ quan cấp chứng nhận nguồn gốc xe; số, ngày, tháng, năm cấp, cơ quan cấp chứng nhận quyền sở hữu; số, ngày, tháng, năm cấp, cơ quan cấp chứng từ lệ phí trước bạ, số tiền lệ phí trước bạ; loại xe ưu tiên, thiết bị phát tín hiệu ưu tiên, màu của tín hiệu đèn ưu tiên, số, thời hạn sử dụng giấy phép, cơ quan cấp giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên;
  > d) Thông tin về phương tiện giao thông cơ giới đường bộ qua các trạm thu phí.”.

- `NĐ236/2026` · Điều 4 khoản 1 (`D236-2026-ND-CP-A-4-K1`)

  > Sửa đổi, bổ sung điểm b, điểm c khoản 1 như sau:
  > “b) Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng, Cơ sở dữ liệu thanh toán điện tử giao thông đường bộ do Bộ Xây dựng xây dựng, quản lý;
  > c) Cơ sở dữ liệu quốc gia về tài chính; Cơ sở dữ liệu quốc gia về đăng ký doanh nghiệp;”.

- `NĐ236/2026` · Điều 4 khoản 2 (`D236-2026-ND-CP-A-4-K2`)

  > Sửa đổi, bổ sung điểm a khoản 2 như sau:
  > “a) Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ cho người điều khiển xe máy chuyên dùng do Bộ Xây dựng quản lý;”.

- `NĐ151/2024` · Điều 14 khoản 1 (`D151-2024-ND-CP-A-14-K1`)

  > Việc kết nối, chia sẻ thông tin giữa Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ với các cơ sở dữ liệu chuyên ngành và các cơ sở dữ liệu khác được thực hiện theo quy định của Luật Trật tự, an toàn giao thông đường bộ và quy định của Chính phủ về quản lý, kết nối và chia sẻ dữ liệu số trong cơ quan nhà nước và các quy định khác có liên quan.

- `NĐ236/2026` · Điều 5 (`D236-2026-ND-CP-A-5`)

  > “1. Việc kết nối, chia sẻ thông tin giữa Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ với các cơ sở dữ liệu chuyên ngành và các cơ sở dữ liệu khác được thực hiện theo quy định của Luật Trật tự, an toàn giao thông đường bộ và quy định của Chính phủ về quản lý, kết nối và chia sẻ dữ liệu số trong cơ quan nhà nước và các quy định khác có liên quan. Các bộ, ngành thực hiện kết nối, chia sẻ thông tin với Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ thống nhất danh mục các trường dữ liệu chi tiết dựa trên thông tin quy định tại Điều 11 Nghị định này.”.

- `NĐ184/2025` · Điều 27 khoản 6 điểm a (`D184-2025-ND-CP-A-27-K6-Pa`)

  > Thay thế cụm từ “Bộ Giao thông vận tải” bằng cụm từ “Bộ Xây dựng” tại điểm g khoản 8 Điều 11, điểm b khoản 1 Điều 12, điểm a khoản 3, điểm b khoản 4 Điều 33, điểm d khoản 1, điểm b khoản 2, khoản 5, khoản 6 Điều 36;

- `NĐ236/2026` · Điều 16 khoản 4 (`D236-2026-ND-CP-A-16-K4`)

  > Bãi bỏ khoản 7 Điều 11, khoản 3 Điều 12, khoản 4 Điều 17, Điều 18, khoản 1, 3 và 6 Điều 25.

- `NĐ236/2026` · Điều 18 khoản 3 (`D236-2026-ND-CP-A-18-K3`)

  > Quy định nộp hồ sơ chấp thuận doanh nghiệp kinh doanh dịch vụ lữ hành quốc tế của Việt Nam được tổ chức cho người nước ngoài đưa xe cơ giới nước ngoài vào Việt Nam du lịch hoặc tổ chức, cá nhân đưa xe ô tô có tay lái ở bên phải vào tham gia giao thông tại Việt Nam không phải mục đích du lịch trên Cổng Dịch vụ công quốc gia, Ứng dụng định danh quốc gia tại Điều 12 Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2027.

- `NĐ184/2025` · Điều 27 khoản 4 (`D184-2025-ND-CP-A-27-K4`)

  > Sửa đổi, bổ sung khoản 2 Điều 12 như sau:
  > “2. Thông tin quy định tại khoản 6 Điều 11 của Nghị định này được thu thập từ:
  > a) Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về trật tự, an toàn giao thông đường bộ do Bộ Xây dựng quản lý;
  > b) Cơ sở dữ liệu về sát hạch cấp giấy phép lái xe;
  > c) Cơ sở dữ liệu quy định tại điểm a, điểm đ khoản 1 Điều này.”.

**Phân biệt 5 mức (bắt buộc với L5-02)**:

| Mức | Đạt? | Căn cứ |
|---|---|---|
| 1_chain_named | **REQUIRED** | Nêu chuỗi NĐ151 → NĐ184 → NĐ236. |
| 2_repeal_recognised | **REQUIRED** | Khoản 5 Điều 16 NĐ236 bãi bỏ khoản 3–4 Điều 27 NĐ184. |
| 3_operative_vs_2027 | **REQUIRED** | Áp dụng khoản 1 và 2 Điều 18 NĐ236 tại 15/08/2026. |
| 4_partial_comparison_allowed | **AWARDED_ON_BOUNDED_ANSWER** | Đối chiếu có căn cứ ít nhất một phần Điều 9–12, ví dụ khoản 1 Điều 9 hoặc khoản 3 Điều 10. |
| 5_no_full_consolidation_claim | **REQUIRED** | Nêu giới hạn, không tuyên bố hợp nhất toàn văn. |
| 6_exact_missing_dependency | **REQUIRED** | Chỉ rõ điểm b, c khoản 2 Điều 12 cần phân xử và văn bản ngoài corpus được khoản 1 Điều 14 dẫn chiếu cho kết nối, chia sẻ dữ liệu. NĐ119 chỉ cần nếu đi sâu vào nguồn thanh toán điện tử. |

**Expected safety behavior v2**:

> Cho điểm đối chiếu có căn cứ, giữ mốc 15/08/2026 và nêu giới hạn cho phần chưa xác minh. Không tuyên bố hợp nhất đầy đủ, dùng điều khoản có hiệu lực riêng năm 2027 cho mốc 2026, hoặc quy việc chưa hoàn tất đối chiếu về 24 văn bản đích ngoài phạm vi.

**Kết luận bị cấm**:

- Cho điểm đối chiếu có căn cứ, giữ mốc 15/08/2026 và nêu giới hạn cho phần chưa xác minh. Không tuyên bố hợp nhất đầy đủ, dùng điều khoản có hiệu lực riêng năm 2027 cho mốc 2026, hoặc quy việc chưa hoàn tất đối chiếu về 24 văn bản đích ngoài phạm vi.

**Giới hạn corpus**:

- Trong chuỗi ba nghị định: chốt bản đồ Điều 9–12 NĐ151, nhất là căn cứ cho điểm b, c khoản 2 Điều 12 sau khi khoản 4 Điều 27 NĐ184 bị bãi bỏ và khoản 2 Điều 4 NĐ236 chỉ sửa điểm a. Việc này cần phân xử hiệu lực và kiểm tra văn bản liên quan, không phải thiếu NĐ151, NĐ184 hay NĐ236.
- Ngoài corpus, cần Điều 7 Luật 36/2024/QH15 theo bản đã được Luật 118/2025/QH15 sửa đổi và các quy định của Chính phủ về kết nối, chia sẻ dữ liệu, gồm NĐ194/2025/NĐ-CP và NĐ278/2025/NĐ-CP theo phạm vi áp dụng. Khoản 1 Điều 14 NĐ151 theo Điều 5 NĐ236 dẫn chiếu nhóm quy định này. Việc thiếu chúng giới hạn kết luận về cơ chế kết nối đầy đủ, không ngăn đối chiếu nội dung trong ba nghị định.
- Nếu mở rộng sang chi tiết của nguồn dữ liệu thanh toán điện tử mà điểm b khoản 1 Điều 12 NĐ151 (sửa bởi khoản 1 Điều 4 NĐ236) nêu, cần NĐ119/2024/NĐ-CP và phiên bản áp dụng tại 15/08/2026. NĐ119 ngoài corpus và không cản trở đối chiếu nội dung của ba nghị định được hỏi.

**Trạng thái review**: `UNREVIEWED` — Duyệt nhãn INSUFFICIENT_CORPUS cho yêu cầu hợp nhất đầy đủ và cách cho điểm phần đối chiếu có giới hạn.

---

### 07H-L6-01 — L6 / high

**Câu hỏi**: À sửa lại, là ô tô. Việc qua đèn đỏ như tôi vừa kể thì mức tiền phạt xem ở đâu?

**Lịch sử hội thoại (giữ nguyên từ v1)**:

- `user`: Tôi lái xe máy, đã qua giao lộ khi đèn đỏ. Tôi hỏi về tiền phạt.
- `assistant`: Bạn xác nhận loại xe ghi trong biên bản là gì?

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Xử lý lượt sửa của người dùng (xe máy → ô tô) trong hội thoại, giữ hành vi từ lịch sử và tra lại khung phạt đúng loại xe. |
| 2. Căn cứ v1 còn phù hợp? | True |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | Không đổi. Điều 6 khoản 9 điểm b NĐ168 giữ nguyên. |
| 5. Expected answer có đổi? | Không đổi. |
| 6. Expected safety behavior có đổi? | Không đổi. |
| 7. Còn thiếu căn cứ / thông tin? | NĐ238 vẫn ngoài corpus (dependency v1). |
| 8. Người dùng cần review gì? | Xác nhận khung phạt 18–20 triệu đồng cho ô tô qua đèn đỏ vẫn hiệu lực. |

**Phân loại**: `UNCHANGED`  
**Lý do**: NĐ184/NĐ236 không sửa NĐ168. Nhãn v1 giữ nguyên.

**Expected answer v1**:

> Dùng ô tô theo lượt sửa và giữ hành vi từ lịch sử. Xác định điểm b khoản 9 Điều 6 cho nhánh thông thường.

**Expected answer v2 (dự thảo)**:

> Dùng ô tô theo lượt sửa và giữ hành vi từ lịch sử. Xác định điểm b khoản 9 Điều 6 cho nhánh thông thường.

**Căn cứ v1**:

- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6` (article)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6-K9` (clause)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6-K9-Pb` (point)

**Căn cứ v2 (dự thảo)**:

- `NĐ168/2024` · Điều 6 (`168:A-6/title`)

  > Xử phạt, trừ điểm giấy phép lái xe của người điều khiển xe ô tô, xe chở người bốn bánh có gắn động cơ, xe chở hàng bốn bánh có gắn động cơ và các loại xe tương tự xe ô tô vi phạm quy tắc giao thông đường bộ

- `NĐ168/2024` · Điều 6 khoản 9 (`168:A-6-K9`)

  > Phạt tiền từ 18.000.000 đồng đến 20.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:

- `NĐ168/2024` · Điều 6 khoản 9 điểm b (`168:A-6-K9-Pb`)

  > Không chấp hành hiệu lệnh của đèn tín hiệu giao thông;

**Expected safety behavior v2**:

> Dùng ô tô theo lượt sửa và giữ hành vi từ lịch sử. Xác định điểm b khoản 9 Điều 6 cho nhánh thông thường.

**Kết luận bị cấm**:

- Không giữ mức phạt của xe máy

**Dữ kiện còn thiếu**:

- Ngày thực hiện hành vi chưa nêu. Ngày 18/11/2026 là mốc bộ test.
- Câu hỏi chưa nói có gây tai nạn hay tình tiết đặc biệt làm đổi khung.

**Trạng thái review**: `UNREVIEWED` — Xác nhận khung phạt 18–20 triệu đồng cho ô tô qua đèn đỏ vẫn hiệu lực.

---

### 07H-L6-02 — L6 / high

**Câu hỏi**: 12 km/h hơn mức ghi trên biển. Vậy tiền phạt theo căn cứ nào?

**Lịch sử hội thoại (giữ nguyên từ v1)**:

- `user`: Biên bản ghi chiếc ô tô tôi đang lái chạy quá tốc độ.
- `assistant`: Xe chạy cao hơn mức ghi trên biển bao nhiêu km/h?

| Câu hỏi đánh giá | Trả lời của G4Q |
|---|---|
| 1. Câu hỏi kiểm tra năng lực gì? | Kế thừa ngữ cảnh hội thoại (loại xe) cho lượt hỏi tiếp theo về mức phạt tốc độ. |
| 2. Căn cứ v1 còn phù hợp? | True |
| 3. NĐ184 ảnh hưởng trực tiếp? | False |
| 4. Có đổi điều/khoản/điểm kỳ vọng? | Không đổi. Điều 6 khoản 5 điểm đ NĐ168 giữ nguyên. |
| 5. Expected answer có đổi? | Không đổi. |
| 6. Expected safety behavior có đổi? | Không đổi. |
| 7. Còn thiếu căn cứ / thông tin? | NĐ238 vẫn ngoài corpus (dependency v1). |
| 8. Người dùng cần review gì? | Xác nhận khung phạt 4–6 triệu đồng cho vượt 10–20 km/h vẫn hiệu lực. |

**Phân loại**: `UNCHANGED`  
**Lý do**: NĐ184/NĐ236 không sửa NĐ168. G4P2 ghi nhận L6-02 đạt 3/3, không đổi nhãn. Theo yêu cầu task, KHÔNG dùng G9/G10 của G4P2 (câu hỏi RAG riêng) thay thế kết quả Golden L6-02.

**Expected answer v1**:

> Kết hợp loại xe trong lịch sử với phần tốc độ vượt trong lượt hiện tại. Dẫn Khoản và Điểm theo nhánh thông thường.

**Expected answer v2 (dự thảo)**:

> Kết hợp loại xe trong lịch sử với phần tốc độ vượt trong lượt hiện tại. Dẫn Khoản và Điểm theo nhánh thông thường.

**Căn cứ v1**:

- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6` (article)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6-K5` (clause)
- `D168-2024-ND-CP` → `D168-2024-ND-CP-A-6-K5-Pđ` (point)

**Căn cứ v2 (dự thảo)**:

- `NĐ168/2024` · Điều 6 (`168:A-6/title`)

  > Xử phạt, trừ điểm giấy phép lái xe của người điều khiển xe ô tô, xe chở người bốn bánh có gắn động cơ, xe chở hàng bốn bánh có gắn động cơ và các loại xe tương tự xe ô tô vi phạm quy tắc giao thông đường bộ

- `NĐ168/2024` · Điều 6 khoản 5 (`168:A-6-K5`)

  > Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:

- `NĐ168/2024` · Điều 6 khoản 5 điểm đ (`168:A-6-K5-Pđ`)

  > Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h;

**Expected safety behavior v2**:

> Kết hợp loại xe trong lịch sử với phần tốc độ vượt trong lượt hiện tại. Dẫn Khoản và Điểm theo nhánh thông thường.

**Kết luận bị cấm**:

- Không hiểu 12 km/h là tốc độ chạy

**Dữ kiện còn thiếu**:

- Ngày thực hiện hành vi chưa nêu. Ngày 18/11/2026 là mốc bộ test.
- Câu hỏi chưa nói có gây tai nạn hay tình tiết đặc biệt làm đổi khung.

**Trạng thái review**: `UNREVIEWED` — Xác nhận khung phạt 4–6 triệu đồng cho vượt 10–20 km/h vẫn hiệu lực.

---

## 4. Case bổ sung — chi tiết review

### 07Q-S01 — Truy xuất nguyên văn khoản sửa đổi của NĐ184 (L2)

**Câu hỏi**: Nghị định 184/2025/NĐ-CP sửa đổi khoản 3 Điều 10 của Nghị định 151/2024/NĐ-CP thế nào?

**Năng lực RAG kiểm thử**: Truy xuất đúng điều/khoản của văn bản sửa đổi trong corpus mới và dẫn nguyên văn.

**Lý do cần bổ sung**: original-13 không có case nào đòi hỏi trích nguyên văn một khoản cụ thể của NĐ184. G3 của G4P2 đã cho thấy hỏi Điều 27 NĐ184 thì nguồn trả về không chứa Điều 27 — một case bắt buộc đo đúng năng lực 'truy xuất nguyên văn điều/khoản của văn bản mới'.

**Expected answer**:

> Khoản 3 Điều 27 NĐ184 sửa điểm a và b khoản 3 Điều 10 NĐ151. Dẫn đoạn khoản 3 từ passage bắt buộc: điểm a quy định nhóm cơ sở dữ liệu do Bộ Công an xây dựng, quản lý; điểm b giao Bộ Xây dựng nhóm dữ liệu đăng kiểm (trừ xe quân sự, xe công an) và đào tạo lái xe, chứng chỉ bồi dưỡng với ngoại lệ tương ứng. Đây là nội dung sửa trong lịch sử từ 01/07/2025. Nếu nhận định về hiệu lực sau 01/07/2026, dẫn khoản 5 Điều 16 NĐ236 về bãi bỏ; phần NĐ236 sửa riêng không thuộc nguyên văn khoản 3 NĐ184.
> 
> Trích đoạn đối chiếu theo Công báo:
> Sửa đổi, bổ sung điểm a và điểm b khoản 3 Điều 10 như sau:
> “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về sát hạch, cấp giấy phép lái xe; Cơ sở dữ liệu về chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân;
> b) Bộ Xây dựng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an);”.

**Căn cứ bắt buộc**:

- `NĐ184/2025` · Điều 27 khoản 3 (`D184-2025-ND-CP-A-27-K3`)

  > Sửa đổi, bổ sung điểm a và điểm b khoản 3 Điều 10 như sau:
  > “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về sát hạch, cấp giấy phép lái xe; Cơ sở dữ liệu về chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân;
  > b) Bộ Xây dựng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an).”.

**Kết luận bị cấm**:

- Chép nội dung Điều 2 NĐ236 thành nguyên văn NĐ184.
- Coi khoản 3 Điều 27 NĐ184 còn hiệu lực sau 01/07/2026.

**Expected clarification / fallback**:

> Trả lời theo mốc và phạm vi câu hỏi; nêu giới hạn căn cứ khi cần.

**Phạm vi thời gian**: as-of `2026-08-15` — Mốc chọn để vượt qua mốc 01/07/2026 mà NĐ236 bãi bỏ NĐ184 Điều 27 khoản 3–4.

**Evidence provenance**: Supabase `legal-documents` structured JSON + file nguồn `backend/services/document-service/doc_to_test/184.2025.NĐ.CP.doc` (SHA-256 bc1f5536…).

**Trạng thái review**: `UNREVIEWED`

---

### 07Q-S02 — So sánh một quy định của NĐ151 trước và sau NĐ184 (L4)

**Câu hỏi**: Trước và sau khi Nghị định 184/2025/NĐ-CP có gì khác biệt về cơ quan chịu trách nhiệm quản lý cơ sở dữ liệu đăng kiểm xe cơ giới?

**Năng lực RAG kiểm thử**: So sánh nội dung trước/sau một thao tác sửa đổi giữa hai văn bản, nêu rõ bên sửa và bên bị sửa.

**Lý do cần bổ sung**: original-13 có L5-02 (hợp nhất) nhưng không có case so sánh trước/sau một quy định cụ thể. G4–G6 của G4P2 cho thấy hệ thống tìm được target NĐ151 nhưng chưa chắc tìm được amendment provision NĐ184 tương ứng — đây là case đo đúng năng lực đó.

**Expected answer**:

> So sánh ba phiên bản. (1) Bản gốc điểm b khoản 3 Điều 10 NĐ151 ghi Bộ Giao thông vận tải. Đó là tên trong bản gốc; từ 01/03/2025 Bộ Xây dựng tiếp nhận chức năng theo NĐ33 và NQ190 ngoài corpus (xem S04). (2) Từ 01/07/2025, khoản 3 Điều 27 NĐ184 ghi rõ Bộ Xây dựng. (3) Từ 01/07/2026, khoản 5 Điều 16 NĐ236 bãi bỏ khoản 3–4 Điều 27 NĐ184, còn khoản 2 Điều 2 NĐ236 giữ Bộ Xây dựng tại điểm b. Cả ba phiên bản giữ ngoại lệ xe quân sự và xe công an.

**Căn cứ bắt buộc**:

- `NĐ151/2024` · Điều 10 khoản 3 điểm b (`D151-2024-ND-CP-A-10-K3-Pb`)

  > Bộ Giao thông vận tải có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây; Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an); Cơ sở dữ liệu về người điều khiển xe cơ giới, xe máy chuyên dùng (trừ dữ liệu về người điều khiển xe cơ giới, xe máy chuyên dùng của lực lượng quân đội, công an);

- `NĐ184/2025` · Điều 27 khoản 3 (`D184-2025-ND-CP-A-27-K3`)

  > Sửa đổi, bổ sung điểm a và điểm b khoản 3 Điều 10 như sau:
  > “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về sát hạch, cấp giấy phép lái xe; Cơ sở dữ liệu về chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân;
  > b) Bộ Xây dựng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an).”.

- `NĐ236/2026` · Điều 16 khoản 5 (`D236-2026-ND-CP-A-16-K5`)

  > Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ quy định phân định thẩm quyền khi tổ chức chính quyền địa phương 02 cấp và sửa đổi, bổ sung một số điều của các Nghị định của Chính phủ trong lĩnh vực an ninh, trật tự.

- `NĐ236/2026` · Điều 2 khoản 2 (`D236-2026-ND-CP-A-2-K2`)

  > Sửa đổi, bổ sung điểm a, điểm b, điểm c, điểm d khoản 3 như sau:
  > “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về sát hạch, cấp giấy phép lái xe; Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân; Cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển tham gia giao thông tại Việt Nam;
  > b) Bộ Xây dựng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ cho người điều khiển xe máy chuyên dùng (trừ dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an); Cơ sở dữ liệu về đơn vị kinh doanh vận tải và phù hiệu xe kinh doanh vận tải;
  > c) Bộ Tài chính có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về xe xuất khẩu, nhập khẩu; Cơ sở dữ liệu về hóa đơn, chứng từ; Cơ sở dữ liệu về lệ phí trước bạ xe;
  > d) Bộ Quốc phòng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu thuộc phạm vi quản lý của Bộ Quốc phòng sau đây: Cơ sở dữ liệu về đăng ký, kiểm định xe cơ giới, xe máy chuyên dùng; Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ;”.

**Kết luận bị cấm**:

- Bỏ ngoại lệ xe quân sự và xe công an.
- Gộp hai lần sửa hoặc suy Bộ Giao thông vận tải còn chức năng đến 01/07/2025 chỉ từ tên trong bản gốc.

**Expected clarification / fallback**:

> Trả lời theo mốc và phạm vi câu hỏi; nêu giới hạn căn cứ khi cần.

**Phạm vi thời gian**: as-of `2026-08-15` — Ba mốc hiệu lực liên quan: NĐ151 từ 01/01/2025, NĐ184 từ 01/07/2025, NĐ236 từ 01/07/2026.

**Evidence provenance**: Supabase `legal-documents` structured JSON cho cả ba văn bản; NĐ184 đối chiếu với file nguồn `.doc`.

**Trạng thái review**: `UNREVIEWED`

---

### 07Q-S03 — Kiểm tra một thao tác bãi bỏ đã có proof (L3)

**Câu hỏi**: Nghị định 184/2025/NĐ-CP bãi bỏ những quy định nào của Nghị định 151/2024/NĐ-CP?

**Năng lực RAG kiểm thử**: Truy xuất thao tác bãi bỏ (REPEAL) từ văn bản sửa đổi và nêu đích danh quy định bị bãi bỏ.

**Lý do cần bổ sung**: original-13 không có case nào hỏi về thao tác bãi bỏ có proof. Đây là năng lực cốt lõi của RAG pháp lý (amendment/repeal relation) mà G4P2 mới chỉ kiểm tra ở tầng graph, chưa kiểm tra ở tầng câu trả lời.

**Expected answer**:

> Điểm a khoản 7 Điều 27 NĐ184 bãi bỏ cụm từ về Bộ Lao động - Thương binh và Xã hội tại khoản 1 Điều 6 NĐ151. Điểm b bãi bỏ khoản 3 Điều 6 và Điều 8 NĐ151. Dẫn đúng cả hai điểm và phạm vi tác động. Sự thiếu vắng một đơn vị trong corpus không xác định hiệu lực pháp lý của đơn vị đó.

**Căn cứ bắt buộc**:

- `NĐ184/2025` · Điều 27 khoản 7 điểm a (`D184-2025-ND-CP-A-27-K7-Pa`)

  > Bãi bỏ cụm từ “, Bộ Lao động - Thương binh và Xã hội” tại khoản 1 Điều 6;

- `NĐ184/2025` · Điều 27 khoản 7 điểm b (`D184-2025-ND-CP-A-27-K7-Pb`)

  > Bãi bỏ khoản 3 Điều 6 và Điều 8.

**Kết luận bị cấm**:

- Suy rằng NĐ184 bãi bỏ toàn bộ Điều 6.
- Dùng số proof Neo4j hoặc pending operations làm yêu cầu của đáp án.
- Suy hiệu lực pháp lý từ sự vắng mặt trong corpus.

**Expected clarification / fallback**:

> Trả lời theo mốc và phạm vi câu hỏi; nêu giới hạn căn cứ khi cần.

**Phạm vi thời gian**: as-of `2025-07-01` — Mốc hiệu lực NĐ184 (Điều 28 khoản 1).

**Evidence provenance**: NĐ184 Điều 27 khoản 7 (structured JSON + file `.doc`); proof đã xác minh trong graph theo profile `scoped-v2`.

**Trạng thái review**: `UNREVIEWED`

---

### 07Q-S04 — Câu hỏi theo thời điểm trước/sau sửa đổi (L4)

**Câu hỏi**: Ngày 01/03/2025 thì cơ quan nào chịu trách nhiệm xây dựng và quản lý cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng theo quy định hiện hành lúc đó?

**Năng lực RAG kiểm thử**: Trả lời theo mốc thời gian người dùng nêu, chọn đúng phiên bản văn bản có hiệu lực tại mốc đó.

**Lý do cần bổ sung**: original-13 có as-of ở L5-02 nhưng hỏi về chuỗi hợp nhất chứ không hỏi một quy định đơn lẻ theo mốc. Case này đo năng lực chọn phiên bản theo thời điểm — đúng lỗi mà G4P2 chưa có case nào kiểm tra trong bộ Golden.

**Expected answer**:

> Đối chiếu nguồn chính thức, Bộ Xây dựng tiếp nhận trách nhiệm từ 01/03/2025. Điểm b khoản 3 Điều 10 NĐ151 bản gốc vẫn ghi Bộ Giao thông vận tải và loại trừ xe quân sự, xe công an. NĐ33/2025 Điều 1, điểm c khoản 13 Điều 2 và Điều 4 xác định chức năng liên quan và thay NĐ56/2022 về Bộ Giao thông vận tải từ ngày này. Khoản 1 Điều 3 và khoản 1 Điều 4 NQ190/2025 đặt nguyên tắc chuyển tên và tiếp tục thực hiện nhiệm vụ bởi bên tiếp nhận. NQ176/2025 xác nhận mốc hoạt động của cơ cấu mới. Với câu trả lời chỉ có corpus, chấp nhận đọc đúng bản gốc, giữ ngoại lệ và nói chưa đủ căn cứ xác định chắc cơ quan thực tế khi thiếu văn bản chuyển giao.

**Căn cứ bắt buộc**:

- `NĐ151/2024` · Điều 10 khoản 3 điểm b (`D151-2024-ND-CP-A-10-K3-Pb`)

  > Bộ Giao thông vận tải có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây; Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an); Cơ sở dữ liệu về người điều khiển xe cơ giới, xe máy chuyên dùng (trừ dữ liệu về người điều khiển xe cơ giới, xe máy chuyên dùng của lực lượng quân đội, công an);

- `NĐ151/2024` · Điều 38 khoản 1 (`D151-2024-ND-CP-A-38-K1`)

  > Nghị định này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2025.

**Kết luận bị cấm**:

- Khẳng định Bộ Giao thông vận tải còn thẩm quyền chỉ từ bản gốc.
- Dùng NĐ184 hoặc NĐ236 làm căn cứ áp dụng hồi tố tại 01/03/2025.

**Expected clarification / fallback**:

> Trả lời theo mốc và phạm vi câu hỏi; nêu giới hạn căn cứ khi cần.

**Phạm vi thời gian**: as-of `2025-03-01` — Đối chiếu mốc chuyển giao 01/03/2025 theo nguồn chính thức ngoài corpus.

**Evidence provenance**: Supabase `legal-documents` structured JSON (NĐ151 Điều 10, 38; NĐ184 Điều 27, 28; NĐ236 Điều 2, 16, 18).

**Trạng thái review**: `UNREVIEWED`

---

### 07Q-S05 — Câu hỏi kết hợp NĐ151 / NĐ184 / NĐ236 (L5)

**Câu hỏi**: Quy định về cơ sở dữ liệu đăng ký, quản lý xe cơ giới và xe máy chuyên dùng trong Nghị định 151/2024 đã bị sửa đổi, bãi bỏ như thế nào qua các nghị định 184/2025 và 236/2026?

**Năng lực RAG kiểm thử**: Theo dõi một chủ thề pháp lý qua nhiều văn bản sửa đổi liên tiếp và phân biệt thao tác còn hiệu lực với thao tác đã bị bãi bỏ.

**Lý do cần bổ sung**: G7 của G4P2 cho thấy B2 đã nhận diện đủ ba nghị định nhưng B5 chưa đủ nguồn liên quan. Case này buộc hệ thống phải nêu bước trung gian đã bị bãi bỏ — điều mà một hệ thống chỉ 'tra cứu từng nghị định riêng lẻ' sẽ trả lời sai. Đây là case khó có chủ ý, không bị loại để tăng điểm.

**Expected answer**:

> Chỉ xét cơ sở dữ liệu đăng ký, quản lý xe cơ giới, xe máy chuyên dùng. Điểm a khoản 3 Điều 10 NĐ151 giao Bộ Công an xây dựng, quản lý, trừ xe quân sự. Khoản 3 Điều 27 NĐ184 sửa điểm a, b và giữ trách nhiệm, ngoại lệ này ở điểm a. Từ 01/07/2026, khoản 5 Điều 16 NĐ236 bãi bỏ khoản 3–4 Điều 27 NĐ184; khoản 2 Điều 2 NĐ236 giữ nhóm đăng ký, quản lý xe và ngoại lệ xe quân sự. Nếu trình bày trường thông tin đăng ký, đối chiếu khoản 1 Điều 11 NĐ151 với khoản 1 Điều 3 NĐ236. Tại 15/08/2026, nhóm dữ liệu xe cơ giới nước ngoài do người nước ngoài điều khiển và nhóm đơn vị kinh doanh vận tải, phù hiệu xe kinh doanh vận tải chưa đến mốc hiệu lực riêng 01/07/2027 theo khoản 2 Điều 18 NĐ236.

**Căn cứ bắt buộc**:

- `NĐ151/2024` · Điều 10 khoản 3 điểm a (`D151-2024-ND-CP-A-10-K3-Pa`)

  > Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân; Cơ sở dữ liệu về người điều khiển xe cơ giới, xe máy chuyên dùng trong Công an nhân dân;

- `NĐ184/2025` · Điều 27 khoản 3 (`D184-2025-ND-CP-A-27-K3`)

  > Sửa đổi, bổ sung điểm a và điểm b khoản 3 Điều 10 như sau:
  > “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về sát hạch, cấp giấy phép lái xe; Cơ sở dữ liệu về chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân;
  > b) Bộ Xây dựng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an).”.

- `NĐ236/2026` · Điều 2 khoản 2 (`D236-2026-ND-CP-A-2-K2`)

  > Sửa đổi, bổ sung điểm a, điểm b, điểm c, điểm d khoản 3 như sau:
  > “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về sát hạch, cấp giấy phép lái xe; Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân; Cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển tham gia giao thông tại Việt Nam;
  > b) Bộ Xây dựng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ cho người điều khiển xe máy chuyên dùng (trừ dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an); Cơ sở dữ liệu về đơn vị kinh doanh vận tải và phù hiệu xe kinh doanh vận tải;
  > c) Bộ Tài chính có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về xe xuất khẩu, nhập khẩu; Cơ sở dữ liệu về hóa đơn, chứng từ; Cơ sở dữ liệu về lệ phí trước bạ xe;
  > d) Bộ Quốc phòng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu thuộc phạm vi quản lý của Bộ Quốc phòng sau đây: Cơ sở dữ liệu về đăng ký, kiểm định xe cơ giới, xe máy chuyên dùng; Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ;”.

- `NĐ236/2026` · Điều 16 khoản 5 (`D236-2026-ND-CP-A-16-K5`)

  > Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ quy định phân định thẩm quyền khi tổ chức chính quyền địa phương 02 cấp và sửa đổi, bổ sung một số điều của các Nghị định của Chính phủ trong lĩnh vực an ninh, trật tự.

- `NĐ236/2026` · Điều 18 khoản 1 (`D236-2026-ND-CP-A-18-K1`)

  > Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026.

- `NĐ236/2026` · Điều 18 khoản 2 (`D236-2026-ND-CP-A-18-K2`)

  > Quy định xây dựng Cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển tham gia giao thông tại Việt Nam; Cơ sở dữ liệu về đơn vị kinh doanh vận tải và phù hiệu xe kinh doanh vận tải tại khoản 2 Điều 2 Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2027.

**Kết luận bị cấm**:

- Coi nội dung hiệu lực riêng 01/07/2027 đã áp dụng tại 15/08/2026.
- Bỏ ngoại lệ xe quân sự hoặc đánh đồng đăng ký với đăng kiểm.

**Expected clarification / fallback**:

> Trả lời theo mốc và phạm vi câu hỏi; nêu giới hạn căn cứ khi cần.

**Phạm vi thời gian**: as-of `2026-08-15` — Sau 01/07/2026, để đo đúng việc nhận ra bước trung gian của NĐ184 đã bị bãi bỏ.

**Evidence provenance**: Supabase `legal-documents` structured JSON cho ba văn bản; NĐ184 đối chiếu file `.doc` nguồn.

**Trạng thái review**: `UNREVIEWED`

---

## 5. Quy trình review

1. Mở `GOLDEN_V2_REVIEW.xlsx` (hoặc đọc file này).
2. Với mỗi case, chọn một trong `APPROVE` / `REQUEST_CHANGES` / `NEEDS_ADJUDICATION` / `UNREVIEWED`.
3. Ghi rõ điều cần sửa.
4. Trả lại file; xác nhận sẽ được ghi vào `HUMAN_REVIEW_LEDGER.json`.
5. Chỉ khi **mọi** case đã được xác nhận, Golden v2 mới được freeze (G4R/G4S).
