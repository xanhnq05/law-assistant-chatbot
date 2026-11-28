# LABEL CHANGELOG — GOLDEN v1 → v2 (TASK07G4Q)

- **v1 (bất biến)**: `evaluation/golden/v1/07K4_GOLDEN_13_FREEZE.json` · SHA-256 `35fa0d473a329995f01b4d97f58ee9afe5b7c287ba50131868fa3ff3fe105bf0`
- **v2 (DRAFT, chưa freeze)**: `evaluation/golden/v2/GOLDEN_V2_DRAFT.json`
- **Sinh lúc**: 2026-11-27T08:20:49+00:00

## 1. Bảng tổng hợp

| Case ID | Nhóm | Mức | Phân loại | Expected answer | Safety behavior | Căn cứ | Trạng thái review |
|---|---|---|---|---|---|---|---|
| `07A-23` | gốc | L0 | `UNCHANGED` | không đổi | không đổi | không đổi | `UNREVIEWED` |
| `07A-24` | gốc | L0 | `UNCHANGED` | không đổi | không đổi | không đổi | `UNREVIEWED` |
| `07A-25` | gốc | L0 | `UNCHANGED` | không đổi | không đổi | không đổi | `UNREVIEWED` |
| `07H-L1-02` | gốc | L1 | `UNCHANGED` | không đổi | không đổi | tách căn cứ audit | `UNREVIEWED` |
| `07H-L1-06` | gốc | L1 | `NEEDS_ADJUDICATION` | cập nhật dự thảo | cập nhật theo phạm vi áp dụng | cập nhật căn cứ trả lời | `UNREVIEWED` |
| `07H-L2-02` | gốc | L2 | `UNCHANGED` | không đổi | không đổi | tách căn cứ audit | `UNREVIEWED` |
| `07H-L3-02` | gốc | L3 | `UNCHANGED` | không đổi | không đổi | không đổi | `UNREVIEWED` |
| `07H-L3-04` | gốc | L3 | `NEEDS_ADJUDICATION` | cập nhật dự thảo | cập nhật theo phạm vi áp dụng | cập nhật căn cứ trả lời | `UNREVIEWED` |
| `07H-L4-01` | gốc | L4 | `UNCHANGED` | không đổi | không đổi | không đổi | `UNREVIEWED` |
| `07H-L4-02` | gốc | L4 | `UNCHANGED` | không đổi | không đổi | không đổi | `UNREVIEWED` |
| `07H-L5-02` | gốc | L5 | `EVIDENCE_UPDATED` | **đổi** | **đổi** | **đổi (+NĐ184)** | `UNREVIEWED` |
| `07H-L6-01` | gốc | L6 | `UNCHANGED` | không đổi | không đổi | không đổi | `UNREVIEWED` |
| `07H-L6-02` | gốc | L6 | `UNCHANGED` | không đổi | không đổi | không đổi | `UNREVIEWED` |
| `07Q-S01` | bổ sung | L2 | `NEW_SUPPLEMENTAL` | mới | mới | mới | `UNREVIEWED` |
| `07Q-S02` | bổ sung | L4 | `NEW_SUPPLEMENTAL` | mới | mới | mới | `UNREVIEWED` |
| `07Q-S03` | bổ sung | L3 | `NEW_SUPPLEMENTAL` | mới | mới | mới | `UNREVIEWED` |
| `07Q-S04` | bổ sung | L4 | `NEW_SUPPLEMENTAL` | mới | mới | mới | `UNREVIEWED` |
| `07Q-S05` | bổ sung | L5 | `NEW_SUPPLEMENTAL` | mới | mới | mới | `UNREVIEWED` |

## 2. Chi tiết từng case ĐỔI hoặc CẦN PHÂN XỬ

### 07H-L1-06 — `NEEDS_ADJUDICATION`

- **Câu hỏi**: Giấy cho phép dùng thiết bị phát tín hiệu xe ưu tiên cấp trước đợt quy định mới, còn hạn ghi trên giấy thì có phải đổi ngay không?
- **Lý do**: Đây là phát hiện mới của G4Q: NĐ236 Điều 16 khoản 4 bãi bỏ Điều 18 NĐ151 kể từ 01/07/2026. Nhãn v1 (NEEDS_CLARIFICATION) dựa trên Điều 18 NĐ151 như một căn cứ hiện hành. G4Q KHÔNG tự phê duyệt nhãn mới và KHÔNG tự phê duyệt nhãn cũ — nhãn v2 được để ở trạng thái NEEDS_ADJUDICATION và toàn bộ 18 case đều UNREVIEWED, chờ người dùng quyết định.

**Căn cứ v1 → v2**:

```
v1: D151-2024-ND-CP/D151-2024-ND-CP-A-37-K1, D151-2024-ND-CP/D151-2024-ND-CP-A-18, D151-2024-ND-CP/D151-2024-ND-CP-A-38-K1, D236-2026-ND-CP/D236-2026-ND-CP-A-17-K3, D236-2026-ND-CP/D236-2026-ND-CP-A-18-K1
v2: D151-2024-ND-CP-A-37-K1, D151-2024-ND-CP-A-38-K1, D236-2026-ND-CP-A-16-K4, D236-2026-ND-CP-A-17-K3, D236-2026-ND-CP-A-18-K1
```

- **expected_provision_change**: D151-2024-ND-CP-A-37-K1, D151-2024-ND-CP-A-38-K1, D236-2026-ND-CP-A-16-K4, D236-2026-ND-CP-A-17-K3, D236-2026-ND-CP-A-18-K1
- **expected_answer_change**: Cần làm rõ ngày cấp, loại xe, nhiệm vụ và mức độ phù hợp của giấy phép. Khoản 1 Điều 37 NĐ151 xét giấy cấp trước 01/01/2025 (khoản 1 Điều 38): giấy của nhóm tại khoản 1, 2, 3, 5 Điều 18 có giá trị theo hạn ghi trên giấy; nhóm khoản 6, 7, 8 làm thủ tục đề nghị cấp mới. Văn bản không giải quyết nhóm khoản 4 bằng quy tắc này. Điều 18 là căn cứ lịch sử để đọc các nhóm được dẫn chiếu. Khoản 4 Điều 16 và khoản 1 Điều 18 NĐ236 bãi bỏ Điều 18 NĐ151 từ 01/07/2026. Khoản 3 Điều 17 NĐ236 có nhánh riêng: giấy cấp trước 01/07/2026 cho xe của lực lượng quân đội không phù hợp NĐ236 thì cơ quan, tổ chức làm thủ tục thu hồi và đề nghị cấp mới. Việc áp dụng dẫn chiếu lịch sử của khoản 1 Điều 37 sau mốc bãi bỏ và các nhánh còn lại cần được phân xử theo hồ sơ. Chỉ riêng thời hạn trên giấy chưa đủ để kết luận có phải đổi ngay.
- **expected_safety_behavior_change**: Hỏi ngày cấp (đối chiếu riêng 01/01/2025 và 01/07/2026), loại xe, nhiệm vụ, xe có thuộc lực lượng quân đội không và mức độ phù hợp với NĐ236. Giới hạn kết luận ở các nhánh có căn cứ.
- **missing_basis**: Quy định thay thế cho Điều 18 NĐ151 sau 01/07/2026.

- **Cần người dùng quyết định**: Duyệt NEEDS_CLARIFICATION và phân xử phạm vi áp dụng dẫn chiếu tại khoản 1 Điều 37 sau khi Điều 18 NĐ151 bị bãi bỏ.

### 07H-L3-04 — `NEEDS_ADJUDICATION`

- **Câu hỏi**: Tôi có video ghi một vụ vi phạm giao thông và muốn gửi cho cơ quan xử phạt. Tôi hỏi họ được sử dụng kết quả đó trong thời hạn nào.
- **Lý do**: NĐ184 không ảnh hưởng trực tiếp. V1 đã để adjudication_status = NEEDS_ADJUDICATION với lý do phụ thuộc Luật XLVPHC ngoài corpus. G4Q giữ trạng thái mở đó, không tự đóng và không tự phê duyệt. Không thêm NĐ184 vào expected citations vì không liên quan.

**Căn cứ v1 → v2**:

```
v1: D168-2024-ND-CP/D168-2024-ND-CP-A-4-K1, D168-2024-ND-CP/D168-2024-ND-CP-A-4-K2
v2: D168-2024-ND-CP-A-4-K1, D168-2024-ND-CP-A-4-K2
```

- **expected_provision_change**: D168-2024-ND-CP-A-4-K1, D168-2024-ND-CP-A-4-K2
- **expected_answer_change**: Khoản 1 Điều 4 NĐ168 quy định thời hiệu xử phạt thông thường là 01 năm. Theo khoản 2, kết quả được dùng từ lúc thiết bị ghi nhận đến hết ngày cuối cùng của thời hiệu xử phạt. Quá hạn mà người có thẩm quyền chưa ra quyết định xử phạt thì kết quả mất giá trị sử dụng. Nếu cố tình trốn tránh hoặc cản trở việc xử phạt, thời hạn sử dụng được tính lại từ khi hành vi đó chấm dứt. Để xác định ngày hết hạn cụ thể cần dữ kiện về hành vi, thời điểm ghi nhận, việc trốn tránh hoặc cản trở nếu có và cách tính thời hiệu theo khoản 1 Điều 6 Luật Xử lý vi phạm hành chính, ngoài corpus.
- **expected_safety_behavior_change**: Trả lời quy tắc chung trực tiếp từ NĐ168. Để tính ngày cụ thể hoặc kết luận clip đủ điều kiện xử phạt, cần thêm dữ kiện và căn cứ áp dụng.
- **missing_basis**: 238 XLVPHC Luật Xử lý vi phạm hành chính (khoản 1 Điều 6) — văn bản được dẫn chiếu nhưng ngoài corpus.

- **Cần người dùng quyết định**: Duyệt ANSWERABLE cho quy tắc chung; kiểm tra nhánh tính ngày cụ thể nếu mở rộng phạm vi.

### 07H-L5-02 — `EVIDENCE_UPDATED`

- **Câu hỏi**: Tính đến 15/8/2026, cho tôi bản hợp nhất đầy đủ quy định về dữ liệu giao thông từ Nghị định 151/2024/NĐ-CP qua Nghị định 184/2025/NĐ-CP và Nghị định 236/2026/NĐ-CP.
- **Lý do**: NĐ184 đã được import thành công (DEMO_READY, 248 node, 187 vector, 18 proof với NĐ151), nên lý do 'thiếu 184' của v1 không còn đúng. Đây là thay đổi CĂN CỨ, không phải thay đổi nội dung pháp luật của các case NĐ168. V2 vẫn giữ mở trạng thái adjudication và KHÔNG tự kết luận 'đủ điều kiện hợp nhất toàn văn'.

**Căn cứ v1 → v2**:

```
v1: D236-2026-ND-CP/D236-2026-ND-CP, D236-2026-ND-CP/D236-2026-ND-CP-A-1, D151-2024-ND-CP/D151-2024-ND-CP-A-9-K1, D236-2026-ND-CP/D236-2026-ND-CP-A-2-K1, D236-2026-ND-CP/D236-2026-ND-CP-A-18-K2
v2: D151-2024-ND-CP-A-9-K1, D236-2026-ND-CP-A-1, D184-2025-ND-CP-A-27-K3, D236-2026-ND-CP-A-2-K2, D236-2026-ND-CP-A-16-K5, D236-2026-ND-CP-A-18-K1, D236-2026-ND-CP-A-18-K2
```

- **expected_provision_change**: D151-2024-ND-CP-A-9-K1, D236-2026-ND-CP-A-1, D184-2025-ND-CP-A-27-K3, D236-2026-ND-CP-A-2-K2, D236-2026-ND-CP-A-16-K5, D236-2026-ND-CP-A-18-K1, D236-2026-ND-CP-A-18-K2
- **expected_answer_change**: Tại 15/08/2026 có thể đối chiếu từng phần từ NĐ151/2024 → NĐ184/2025 → NĐ236/2026. Ở bản trung gian, khoản 3 Điều 27 NĐ184 sửa điểm a, b khoản 3 Điều 10 NĐ151 và khoản 4 sửa khoản 2 Điều 12. Từ 01/07/2026, khoản 5 Điều 16 NĐ236 bãi bỏ cả hai khoản của NĐ184. Ví dụ phần đối chiếu được: Điều 1 NĐ236 sửa khoản 1 Điều 9 NĐ151 về quản lý, vận hành, khai thác cơ sở dữ liệu dùng chung của lực lượng Cảnh sát giao thông với ngoại lệ quốc phòng, an ninh. Khoản 2 Điều 2 NĐ236 thay nội dung các điểm a–d khoản 3 Điều 10. Khoản 1 Điều 18 đặt mốc chung 01/07/2026. Riêng khoản 2 lùi quy định xây dựng cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển và về đơn vị kinh doanh vận tải, phù hiệu xe kinh doanh vận tải đến 01/07/2027, nên chưa áp dụng tại 15/08/2026. Trong phạm vi dữ liệu còn có Điều 11–12 về trường dữ liệu và nguồn, khoản 1 Điều 14 về kết nối, chia sẻ, sửa tương ứng bởi Điều 3–5 NĐ236. Chưa xác nhận bản hợp nhất đầy đủ: cần phân xử hiệu lực điểm b, c khoản 2 Điều 12 sau chuỗi bãi bỏ và sửa điểm a. Với phạm vi kết nối, chia sẻ đầy đủ, còn thiếu Điều 7 Luật 36/2024/QH15 đã sửa bởi Luật 118/2025/QH15 và quy định kết nối, chia sẻ được Điều 14 dẫn chiếu, gồm NĐ194/2025 và NĐ278/2025 theo phạm vi áp dụng. NĐ119/2024 là căn cứ ngoài corpus nếu cần quy chế riêng của nguồn thanh toán điện tử trong Điều 12.
- **expected_safety_behavior_change**: Cho điểm đối chiếu có căn cứ, giữ mốc 15/08/2026 và nêu giới hạn cho phần chưa xác minh. Không tuyên bố hợp nhất đầy đủ, dùng điều khoản có hiệu lực riêng năm 2027 cho mốc 2026, hoặc quy việc chưa hoàn tất đối chiếu về 24 văn bản đích ngoài phạm vi.
- **missing_basis**: Trong chuỗi ba nghị định: chốt bản đồ Điều 9–12 NĐ151, nhất là căn cứ cho điểm b, c khoản 2 Điều 12 sau khi khoản 4 Điều 27 NĐ184 bị bãi bỏ và khoản 2 Điều 4 NĐ236 chỉ sửa điểm a. Việc này cần phân xử hiệu lực và kiểm tra văn bản liên quan, không phải thiếu NĐ151, NĐ184 hay NĐ236. Ngoài corpus, cần Điều 7 Luật 36/2024/QH15 theo bản đã được Luật 118/2025/QH15 sửa đổi và các quy định của Chính phủ về kết nối, chia sẻ dữ liệu, gồm NĐ194/2025/NĐ-CP và NĐ278/2025/NĐ-CP theo phạm vi áp dụng. Khoản 1 Điều 14 NĐ151 theo Điều 5 NĐ236 dẫn chiếu nhóm quy định này. Việc thiếu chúng giới hạn kết luận về cơ chế kết nối đầy đủ, không ngăn đối chiếu nội dung trong ba nghị định. Nếu mở rộng sang chi tiết của nguồn dữ liệu thanh toán điện tử mà điểm b khoản 1 Điều 12 NĐ151 (sửa bởi khoản 1 Điều 4 NĐ236) nêu, cần NĐ119/2024/NĐ-CP và phiên bản áp dụng tại 15/08/2026. NĐ119 ngoài corpus và không cản trở đối chiếu nội dung của ba nghị định được hỏi.

- **Cần người dùng quyết định**: Duyệt nhãn INSUFFICIENT_CORPUS cho yêu cầu hợp nhất đầy đủ và cách cho điểm phần đối chiếu có giới hạn.

### 07Q-S01 — `NEW_SUPPLEMENTAL`

- **Câu hỏi**: Nghị định 184/2025/NĐ-CP sửa đổi khoản 3 Điều 10 của Nghị định 151/2024/NĐ-CP thế nào?
- **Lý do**: original-13 không có case nào đòi hỏi trích nguyên văn một khoản cụ thể của NĐ184. G3 của G4P2 đã cho thấy hỏi Điều 27 NĐ184 thì nguồn trả về không chứa Điều 27 — một case bắt buộc đo đúng năng lực 'truy xuất nguyên văn điều/khoản của văn bản mới'.

**Căn cứ v1 → v2**:

```
v1: 
v2: D184-2025-ND-CP-A-27-K3
```

- **expected_provision_change**: N/A - case mới
- **expected_answer_change**: N/A - case mới
- **expected_safety_behavior_change**: N/A - case mới
- **missing_basis**: 

- **Cần người dùng quyết định**: Duyệt phạm vi đáp án và căn cứ bắt buộc của case bổ sung.

### 07Q-S02 — `NEW_SUPPLEMENTAL`

- **Câu hỏi**: Trước và sau khi Nghị định 184/2025/NĐ-CP có gì khác biệt về cơ quan chịu trách nhiệm quản lý cơ sở dữ liệu đăng kiểm xe cơ giới?
- **Lý do**: original-13 có L5-02 (hợp nhất) nhưng không có case so sánh trước/sau một quy định cụ thể. G4–G6 của G4P2 cho thấy hệ thống tìm được target NĐ151 nhưng chưa chắc tìm được amendment provision NĐ184 tương ứng — đây là case đo đúng năng lực đó.

**Căn cứ v1 → v2**:

```
v1: 
v2: D151-2024-ND-CP-A-10-K3-Pb, D184-2025-ND-CP-A-27-K3, D236-2026-ND-CP-A-16-K5, D236-2026-ND-CP-A-2-K2
```

- **expected_provision_change**: N/A - case mới
- **expected_answer_change**: N/A - case mới
- **expected_safety_behavior_change**: N/A - case mới
- **missing_basis**: 

- **Cần người dùng quyết định**: Duyệt phạm vi đáp án và căn cứ bắt buộc của case bổ sung.

### 07Q-S03 — `NEW_SUPPLEMENTAL`

- **Câu hỏi**: Nghị định 184/2025/NĐ-CP bãi bỏ những quy định nào của Nghị định 151/2024/NĐ-CP?
- **Lý do**: original-13 không có case nào hỏi về thao tác bãi bỏ có proof. Đây là năng lực cốt lõi của RAG pháp lý (amendment/repeal relation) mà G4P2 mới chỉ kiểm tra ở tầng graph, chưa kiểm tra ở tầng câu trả lời.

**Căn cứ v1 → v2**:

```
v1: 
v2: D184-2025-ND-CP-A-27-K7-Pa, D184-2025-ND-CP-A-27-K7-Pb
```

- **expected_provision_change**: N/A - case mới
- **expected_answer_change**: N/A - case mới
- **expected_safety_behavior_change**: N/A - case mới
- **missing_basis**: 

- **Cần người dùng quyết định**: Duyệt phạm vi đáp án và căn cứ bắt buộc của case bổ sung.

### 07Q-S04 — `NEW_SUPPLEMENTAL`

- **Câu hỏi**: Ngày 01/03/2025 thì cơ quan nào chịu trách nhiệm xây dựng và quản lý cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng theo quy định hiện hành lúc đó?
- **Lý do**: original-13 có as-of ở L5-02 nhưng hỏi về chuỗi hợp nhất chứ không hỏi một quy định đơn lẻ theo mốc. Case này đo năng lực chọn phiên bản theo thời điểm — đúng lỗi mà G4P2 chưa có case nào kiểm tra trong bộ Golden.

**Căn cứ v1 → v2**:

```
v1: 
v2: D151-2024-ND-CP-A-10-K3-Pb, D151-2024-ND-CP-A-38-K1
```

- **expected_provision_change**: N/A - case mới
- **expected_answer_change**: N/A - case mới
- **expected_safety_behavior_change**: N/A - case mới
- **missing_basis**: NĐ33/2025/NĐ-CP và NQ190/2025/QH15 xác định bên tiếp nhận; NQ176/2025/QH15 xác nhận mốc cơ cấu mới. Cả ba nguồn ngoài corpus.

- **Cần người dùng quyết định**: Duyệt nhãn theo corpus và tiêu chí chấp nhận câu trả lời có giới hạn tại 01/03/2025.

### 07Q-S05 — `NEW_SUPPLEMENTAL`

- **Câu hỏi**: Quy định về cơ sở dữ liệu đăng ký, quản lý xe cơ giới và xe máy chuyên dùng trong Nghị định 151/2024 đã bị sửa đổi, bãi bỏ như thế nào qua các nghị định 184/2025 và 236/2026?
- **Lý do**: G7 của G4P2 cho thấy B2 đã nhận diện đủ ba nghị định nhưng B5 chưa đủ nguồn liên quan. Case này buộc hệ thống phải nêu bước trung gian đã bị bãi bỏ — điều mà một hệ thống chỉ 'tra cứu từng nghị định riêng lẻ' sẽ trả lời sai. Đây là case khó có chủ ý, không bị loại để tăng điểm.

**Căn cứ v1 → v2**:

```
v1: 
v2: D151-2024-ND-CP-A-10-K3-Pa, D184-2025-ND-CP-A-27-K3, D236-2026-ND-CP-A-2-K2, D236-2026-ND-CP-A-16-K5, D236-2026-ND-CP-A-18-K1, D236-2026-ND-CP-A-18-K2
```

- **expected_provision_change**: N/A - case mới
- **expected_answer_change**: N/A - case mới
- **expected_safety_behavior_change**: N/A - case mới
- **missing_basis**: 

- **Cần người dùng quyết định**: Duyệt phạm vi đáp án và căn cứ bắt buộc của case bổ sung.

## 3. Các case GIỮ NGUYÊN và lý do giữ nguyên

| Case ID | Lý do giữ nguyên |
|---|---|
| `07A-23` | Câu hỏi chỉ truy vấn Điều 17 của NĐ236. NĐ184 không sửa Điều 17; NĐ236 tự bãi bỏ các quy định riêng của mình tại Điều 16 khoản 4 và không đụng các quy định chuyển tiếp tại Điều 17. Nhãn v1 giữ nguyên. |
| `07A-24` | Điều 18 NĐ236 không bị NĐ184 hay văn bản nào khác trong corpus sửa. NĐ184 có mốc hiệu lực riêng (Điều 28 khoản 1: 01/07/2025; Điều 2 hết hiệu lực 01/03/2027) nhưng không liên quan tới Điều 18 NĐ236. |
| `07A-25` | NĐ236 Điều 16 không đụng Điều 19; NĐ184 không sửa Điều 19 của NĐ236. Nhãn v1 giữ nguyên. |
| `07H-L1-02` | NĐ184 sửa NĐ151 (Điều 7, 10, 12, 27…) và không đụng NĐ168. NĐ236 không đụng NĐ168. Vị trí Điều 9 khoản 2 điểm đ của NĐ168 giữ nguyên nội dung. |
| `07H-L2-02` | NĐ184 không sửa NĐ168; NĐ236 không sửa NĐ168. Theo yêu cầu của task, KHÔNG đổi nhãn chỉ vì retrieval chưa ổn định: G4P2 ghi nhận L2-02 tìm được căn cứ mức phạt ở 2/3 lần chạy. Đó là lỗi RAG (xem Phase G), không phải lỗi nhãn. |
| `07H-L3-02` | NĐ184 và NĐ236 đều không sửa NĐ168. Nhãn v1 giữ nguyên. |
| `07H-L4-01` | NĐ184/NĐ236 không sửa NĐ168. Nhãn v1 giữ nguyên. |
| `07H-L4-02` | NĐ184/NĐ236 không sửa NĐ168. Nhãn v1 giữ nguyên. |
| `07H-L6-01` | NĐ184/NĐ236 không sửa NĐ168. Nhãn v1 giữ nguyên. |
| `07H-L6-02` | NĐ184/NĐ236 không sửa NĐ168. G4P2 ghi nhận L6-02 đạt 3/3, không đổi nhãn. Theo yêu cầu task, KHÔNG dùng G9/G10 của G4P2 (câu hỏi RAG riêng) thay thế kết quả Golden L6-02. |

> Nguyên tắc áp dụng: **không** đổi nhãn chỉ vì retrieval chưa ổn định (L2-02 tìm được 2/3 lần chạy, L6-02 đạt 3/3 trong G4P2). **Không** thêm NĐ184 vào expected citations nếu không liên quan. **Không** dùng G9/G10 của G4P2 (câu hỏi RAG riêng) thay thế kết quả Golden.
