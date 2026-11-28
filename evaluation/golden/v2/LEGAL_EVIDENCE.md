# CĂN CỨ PHÁP LÝ — GOLDEN v2 (TASK07G4Q)

Ngày kiểm tra nguồn: **2026-11-27**. Corpus được đọc ở chế độ **read-only** (Supabase bucket `legal-documents`, Private; Neo4j Aura; Pinecone `law-rag-v1`). Không re-import, không sửa, không xóa dữ liệu.

## 1. Danh mục văn bản được audit

### D151-2024-ND-CP — 151/2024/NĐ-CP

- **Tiêu đề**: Quy định chi tiết một số điều và biện pháp thi hành Luật Trật tự, an toàn giao thông đường bộ
- **Ngày ban hành**: 2024-11-15
- **Ngày hiệu lực**: 2025-01-01
- **Trạng thái metadata**: `partial_expired`
- **Số lượng**: 39 điều / 142 khoản / 175 điểm
- **SHA-256 raw JSON**: `5c1abdb6f4281f72870e9b8af37e4dc1175b3d76c1d69b69d77a1aa5750d8a66`
- **URL nguồn chính thức**: https://vanban.chinhphu.vn/?docid=211956&pageid=27160

### D168-2024-ND-CP — 168/2024/NĐ-CP

- **Tiêu đề**: Quy định xử phạt vi phạm hành chính trong lĩnh vực trật tự, an toàn giao thông đường bộ
- **Ngày ban hành**: 2024-12-26
- **Ngày hiệu lực**: 2025-01-01
- **Trạng thái metadata**: `active`
- **Số lượng**: 55 điều / 332 khoản / 909 điểm
- **SHA-256 raw JSON**: `63d3e7b9bba8cf81d20440a8e5a0b4894d003d1df9fe1c90d9becb0cdbb730be`
- **URL nguồn chính thức**: https://vanban.chinhphu.vn/?docid=212167&pageid=27160

### D184-2025-ND-CP — 184/2025/NĐ-CP

- **Tiêu đề**: Phân định thẩm quyền của chính quyền địa phương theo mô hình tổ chức chính quyền địa phương 02 cấp trong lĩnh vực quản lý nhà nước của Bộ Công an và sửa đổi, bổ sung một số điều của các Nghị định của Chính phủ trong lĩnh vực an ninh, trật tự
- **Ngày ban hành**: 2025-07-01
- **Ngày hiệu lực**: 2025-07-01
- **Trạng thái metadata**: `active`
- **Số lượng**: 28 điều / 159 khoản / 59 điểm
- **SHA-256 raw JSON**: `2c88317a0aa9633df8f191028acd34ebb596da64287c01c0af496e4234506712`
- **URL nguồn chính thức**: https://vanban.chinhphu.vn/?classid=1&docid=214457&pageid=27160&typegroupid=4

### D236-2026-ND-CP — 236/2026/NĐ-CP

- **Tiêu đề**: Sửa đổi, bổ sung một số điều của Nghị định số 151/2024/NĐ-CP ngày 15 tháng 11 năm 2024 của Chính phủ quy định chi tiết một số điều và biện pháp thi hành Luật Trật tự, an toàn giao thông đường bộ được sửa đổi, bổ sung bởi Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ
- **Ngày ban hành**: 2026-06-26
- **Ngày hiệu lực**: 2026-07-01
- **Trạng thái metadata**: `active`
- **Số lượng**: 19 điều / 32 khoản / 0 điểm
- **SHA-256 raw JSON**: `a260d0df47f64217b0aa97a22b078fc592314de539cc90ffe702d8b1557edf92`
- **URL nguồn chính thức**: https://vanban.chinhphu.vn/?docid=218618&pageid=27160

## 2. Phát hiện pháp lý quan trọng của G4Q

### 2.1 NĐ236 Điều 16 khoản 5 — bãi bỏ NĐ184 Điều 27 khoản 3 và khoản 4

> Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ quy định phân định thẩm quyền khi tổ chức chính quyền địa phương 02 cấp và sửa đổi, bổ sung một số điều của các Nghị định của Chính phủ trong lĩnh vực an ninh, trật tự.

Hiệu lực: **01/07/2026** (theo khoản 1 Điều 18 NĐ236). Nghĩa là **phần NĐ184 trong chuỗi** mà `07H-L5-02` hỏi đã bị NĐ236 bãi bỏ tại mốc as-of 15/08/2026 của case. Bản thay thế là NĐ236 Điều 2 khoản 2 (điểm a, b, c, d) và Điều 4 khoản 2.

### 2.2 NĐ236 Điều 16 khoản 4 — bãi bỏ Điều 18 NĐ151

> Bãi bỏ khoản 7 Điều 11, khoản 3 Điều 12, khoản 4 Điều 17, Điều 18, khoản 1, 3 và 6 Điều 25.

Hiệu lực: **01/07/2026**. Điều 18 NĐ151 là danh mục loại xe ưu tiên mà nhãn v1 của `07H-L1-06` dùng làm căn cứ để phân nhánh khoản 1 Điều 37 NĐ151. NĐ236 **không** ban hành lại danh mục này → vấn đề cần phân xử.

### 2.3 NĐ236 Điều 2 khoản 2 — bản quy định hiện hành về cơ sở dữ liệu chuyên ngành

> Sửa đổi, bổ sung điểm a, điểm b, điểm c, điểm d khoản 3 như sau:
“a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về sát hạch, cấp giấy phép lái xe; Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân; Cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển tham gia giao thông tại Việt Nam;
b) Bộ Xây dựng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ cho người điều khiển xe máy chuyên dùng (trừ dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an); Cơ sở dữ liệu về đơn vị kinh doanh vận tải và phù hiệu xe kinh doanh vận tải;
c) Bộ Tài chính có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về xe xuất khẩu, nhập khẩu; Cơ sở dữ liệu về hóa đơn, chứng từ; Cơ sở dữ liệu về lệ phí trước bạ xe;
d) Bộ Quốc phòng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu thuộc phạm vi quản lý của Bộ Quốc phòng sau đây: Cơ sở dữ liệu về đăng ký, kiểm định xe cơ giới, xe máy chuyên dùng; Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ;”.

### 2.4 NĐ184 Điều 27 khoản 3 — sửa đổi NĐ151 Điều 10 khoản 3 điểm a, b

> Sửa đổi, bổ sung điểm a và điểm b khoản 3 Điều 10 như sau:
“a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian điều khiển phương tiện của người lái xe (trừ xe quân sự); Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng trong Công an nhân dân; Cơ sở dữ liệu về sát hạch, cấp giấy phép lái xe; Cơ sở dữ liệu về chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ trong Công an nhân dân;
b) Bộ Xây dựng có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an).”.

### 2.5 NĐ184 Điều 27 khoản 7 — bãi bỏ khoản 3 Điều 6 và Điều 8 NĐ151

> Bãi bỏ một số quy định như sau:

### 2.6 NĐ184 Điều 28 — hiệu lực

> 1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2025.
2. Điều 2 của Nghị định này hết hiệu lực kể từ ngày 01 tháng 3 năm 2027 trừ các trường hợp sau:
a) Bộ Công an báo cáo Chính phủ đề xuất và được Quốc hội quyết định kéo dài thời gian áp dụng Điều này;
b) Luật có quy định về thẩm quyền quy định tại Điều 2 của Nghị định này được thông qua kể từ ngày 01 tháng 7 năm 2025 và có hiệu lực trước ngày 01 tháng 3 năm 2027 thì quy định tương ứng trong Nghị định này hết hiệu lực tại thời điểm Luật đó có hiệu lực.
3. Trong thời gian các quy định của Nghị định này có hiệu lực, nếu quy định về thẩm quyền trong Nghị định này khác với các văn bản quy phạm pháp luật có liên quan thì thực hiện theo quy định tại Nghị định này.
4. Các bộ, cơ quan trung ương, Ủy ban nhân dân, Hội đồng nhân dân cấp tỉnh có trách nhiệm tổ chức triển khai Nghị định này.

### 2.7 NĐ151 Điều 37 khoản 1 — quy tắc chuyển tiếp của giấy phép thiết bị phát tín hiệu

> Giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho các đối tượng quy định tại khoản 1, khoản 2, khoản 3, khoản 5 Điều 18 của Nghị định này thì có giá trị theo thời hạn ghi trên giấy phép; giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho các đối tượng quy định tại khoản 6, khoản 7, khoản 8 Điều 18 của Nghị định này thì cơ quan, tổ chức đã được cấp giấy phép trước đó thực hiện trình tự, thủ tục đề nghị cấp mới giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên theo quy định tại Chương IV của Nghị định này.

## 3. Bảng mapping căn cứ theo case

### 07A-23

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 17 khoản 1` (`236:A-17-K1`) | D236-2026-ND-CP | clause | Đối với hồ sơ đề nghị giải quyết thủ tục hành chính quy định tại Nghị định số 151/2024/NĐ-CP đã được các cơ quan có thẩm quyền tiếp nhận hoặc đã được đóng dấu bưu chính trước ngày Nghị định này có hiệu lực thì thực hiện theo quy định của pháp luật đang có hiệu lực điều chỉnh thủ tục hành chính đó tại thời điểm hồ sơ được tiếp nhận. |
| `Điều 17 khoản 2` (`236:A-17-K2`) | D236-2026-ND-CP | clause | Đối với hồ sơ đề nghị giải quyết thủ tục hành chính được cắt giảm quy định tại Nghị định này đã được cơ quan có thẩm quyền tiếp nhận hoặc đã được đóng dấu bưu chính trước ngày Nghị định này có hiệu lực thì cơ quan có thẩm quyền tiếp nhận thực hiện thông báo về việc cắt giảm thủ tục hành chính và trả hồ sơ cho cơ quan, tổ chức, cá nhân (nếu có yêu cầu). |
| `Điều 17 khoản 3` (`236:A-17-K3`) | D236-2026-ND-CP | clause | Trường hợp giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho xe của lực lượng quân đội không phù hợp với quy định tại Nghị định này thì cơ quan, tổ chức đã được cấp giấy phép trước đó thực hiện trình tự, thủ tục thu hồi và đề nghị cấp mới giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên. |
| `Điều 18 khoản 1` (`236:A-18-K1`) | D236-2026-ND-CP | clause | Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026. |

### 07A-24

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 18 khoản 1` (`236:A-18-K1`) | D236-2026-ND-CP | clause | Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026. |
| `Điều 18 khoản 2` (`236:A-18-K2`) | D236-2026-ND-CP | clause | Quy định xây dựng Cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển tham gia giao thông tại Việt Nam; Cơ sở dữ liệu về đơn vị kinh doanh vận tải và phù hiệu xe kinh doanh vận tải tại khoản 2 Điều 2 Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2027. |
| `Điều 18 khoản 3` (`236:A-18-K3`) | D236-2026-ND-CP | clause | Quy định nộp hồ sơ chấp thuận doanh nghiệp kinh doanh dịch vụ lữ hành quốc tế của Việt Nam được tổ chức cho người nước ngoài đưa xe cơ giới nước ngoài vào Việt Nam du lịch hoặc tổ chức, cá nhân đưa xe ô tô có tay lái ở bên phải vào tham gia giao thông tại Việt Nam không phải mục đích du lịch trên Cổng Dịch vụ công quốc gia, Ứng dụng định danh quốc gia tại Điều 12 Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7  … |
| `Điều 28` (`184:A-28`) | D184-2025-ND-CP | article | 1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2025. 2. Điều 2 của Nghị định này hết hiệu lực kể từ ngày 01 tháng 3 năm 2027 trừ các trường hợp sau: a) Bộ Công an báo cáo Chính phủ đề xuất và được Quốc hội quyết định kéo dài thời gian áp dụng Điều này; b) Luật có quy định về thẩm quyền quy định tại Điều 2 của Nghị định này được thông qua kể từ ngày 01 tháng 7 năm 2025 và có hiệu lực trước ngày 01 tháng  … |

### 07A-25

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 19` (`236:A-19`) | D236-2026-ND-CP | article | Bộ trưởng, Thủ trưởng cơ quan ngang bộ, Chủ tịch Ủy ban nhân dân tỉnh, thành phố trực thuộc trung ương và các cơ quan, tổ chức, cá nhân có liên quan chịu trách nhiệm thi hành Nghị định này./. |

### 07H-L1-02

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 9` (`168:A-9/title`) | D168-2024-ND-CP | article | Xử phạt người điều khiển xe đạp, xe đạp máy, người điều khiển xe thô sơ khác vi phạm quy tắc giao thông đường bộ |
| `Điều 9 khoản 2` (`168:A-9-K2`) | D168-2024-ND-CP | clause | Phạt tiền từ 150.000 đồng đến 250.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây: |
| `Điều 9 khoản 2 điểm đ` (`168:A-9-K2-Pđ`) | D168-2024-ND-CP | point | Không chấp hành hiệu lệnh của đèn tín hiệu giao thông. |

### 07H-L1-06

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 37 khoản 1` (`D151-2024-ND-CP-A-37-K1`) | D151-2024-ND-CP | clause | Giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho các đối tượng quy định tại khoản 1, khoản 2, khoản 3, khoản 5 Điều 18 của Nghị định này thì có giá trị theo thời hạn ghi trên giấy phép; giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho các đối tượng quy định tại khoản 6, khoản 7, khoản 8 Điều 18 của Nghị đ … |
| `Điều 38 khoản 1` (`D151-2024-ND-CP-A-38-K1`) | D151-2024-ND-CP | clause | Nghị định này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2025. |
| `Điều 16 khoản 4` (`D236-2026-ND-CP-A-16-K4`) | D236-2026-ND-CP | clause | Bãi bỏ khoản 7 Điều 11, khoản 3 Điều 12, khoản 4 Điều 17, Điều 18, khoản 1, 3 và 6 Điều 25. |
| `Điều 17 khoản 3` (`D236-2026-ND-CP-A-17-K3`) | D236-2026-ND-CP | clause | Trường hợp giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho xe của lực lượng quân đội không phù hợp với quy định tại Nghị định này thì cơ quan, tổ chức đã được cấp giấy phép trước đó thực hiện trình tự, thủ tục thu hồi và đề nghị cấp mới giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên. |
| `Điều 18 khoản 1` (`D236-2026-ND-CP-A-18-K1`) | D236-2026-ND-CP | clause | Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026. |
| `Điều 18` (`D151-2024-ND-CP-A-18`) | D151-2024-ND-CP | article | 1. Xe chữa cháy của Cảnh sát phòng cháy, chữa cháy và cứu nạn, cứu hộ và xe chữa cháy của các lực lượng khác được huy động đi làm nhiệm vụ chữa cháy. 2. Xe của lực lượng quân sự đi làm nhiệm vụ khẩn cấp bao gồm: xe quân sự đi thực hiện nhiệm vụ chỉ huy chữa cháy, cứu nạn, cứu hộ, chỉ huy tác chiến, thông tin làm nhiệm vụ hoả tốc, chỉ huy đoàn hành quân, xe làm nhiệm vụ kiểm soát quân sự, kiểm tra xe quân sự, bảo vệ đ … |

### 07H-L2-02

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 6` (`168:A-6/title`) | D168-2024-ND-CP | article | Xử phạt, trừ điểm giấy phép lái xe của người điều khiển xe ô tô, xe chở người bốn bánh có gắn động cơ, xe chở hàng bốn bánh có gắn động cơ và các loại xe tương tự xe ô tô vi phạm quy tắc giao thông đường bộ |
| `Điều 6 khoản 5` (`168:A-6-K5`) | D168-2024-ND-CP | clause | Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây: |
| `Điều 6 khoản 5 điểm đ` (`168:A-6-K5-Pđ`) | D168-2024-ND-CP | point | Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h; |

### 07H-L3-02

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 16` (`168:A-16/title`) | D168-2024-ND-CP | article | Xử phạt người điều khiển xe máy chuyên dùng (kể cả rơ moóc được kéo theo) vi phạm quy định về điều kiện của phương tiện khi tham gia giao thông |
| `Điều 16 khoản 2` (`168:A-16-K2`) | D168-2024-ND-CP | clause | Phạt tiền từ 1.000.000 đồng đến 2.000.000 đồng đối với một trong các hành vi vi phạm sau đây: |
| `Điều 16 khoản 2 điểm d` (`168:A-16-K2-Pd`) | D168-2024-ND-CP | point | Điều khiển xe gắn biển số không đúng với chứng nhận đăng ký xe hoặc gắn biển số không do cơ quan có thẩm quyền cấp (kể cả rơ moóc); |
| `Điều 16 khoản 4` (`168:A-16-K4`) | D168-2024-ND-CP | clause | Ngoài việc bị phạt tiền, người điều khiển phương tiện thực hiện hành vi vi phạm còn bị áp dụng các hình thức xử phạt bổ sung sau đây: |
| `Điều 16 khoản 4 điểm a` (`168:A-16-K4-Pa`) | D168-2024-ND-CP | point | Thực hiện hành vi quy định tại điểm d khoản 2 Điều này bị tịch thu biển số xe; |

### 07H-L3-04

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 4 khoản 1` (`D168-2024-ND-CP-A-4-K1`) | D168-2024-ND-CP | clause | Thời hiệu xử phạt vi phạm hành chính về trật tự, an toàn giao thông trong lĩnh vực giao thông đường bộ là 01 năm. |
| `Điều 4 khoản 2` (`D168-2024-ND-CP-A-4-K2`) | D168-2024-ND-CP | clause | Thời hạn sử dụng kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp để xác định cá nhân, tổ chức vi phạm được tính từ thời điểm phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật của cá nhân, tổ chức ghi nhận được kết quả cho đến hết ngày cuối cùng của thời hiệu xử phạt vi phạm hành chính đối với hành vi vi phạm quy đị … |
| `Điều 4` (`D168-2024-ND-CP-A-4`) | D168-2024-ND-CP | article | 1. Thời hiệu xử phạt vi phạm hành chính về trật tự, an toàn giao thông trong lĩnh vực giao thông đường bộ là 01 năm. 2. Thời hạn sử dụng kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp để xác định cá nhân, tổ chức vi phạm được tính từ thời điểm phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật của cá nhân, tổ chức  … |

### 07H-L4-01

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 6` (`168:A-6/title`) | D168-2024-ND-CP | article | Xử phạt, trừ điểm giấy phép lái xe của người điều khiển xe ô tô, xe chở người bốn bánh có gắn động cơ, xe chở hàng bốn bánh có gắn động cơ và các loại xe tương tự xe ô tô vi phạm quy tắc giao thông đường bộ |
| `Điều 6 khoản 9` (`168:A-6-K9`) | D168-2024-ND-CP | clause | Phạt tiền từ 18.000.000 đồng đến 20.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây: |
| `Điều 6 khoản 9 điểm b` (`168:A-6-K9-Pb`) | D168-2024-ND-CP | point | Không chấp hành hiệu lệnh của đèn tín hiệu giao thông; |
| `Điều 6 khoản 5` (`168:A-6-K5`) | D168-2024-ND-CP | clause | Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây: |
| `Điều 6 khoản 5 điểm đ` (`168:A-6-K5-Pđ`) | D168-2024-ND-CP | point | Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h; |

### 07H-L4-02

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 9` (`168:A-9/title`) | D168-2024-ND-CP | article | Xử phạt người điều khiển xe đạp, xe đạp máy, người điều khiển xe thô sơ khác vi phạm quy tắc giao thông đường bộ |
| `Điều 9 khoản 2` (`168:A-9-K2`) | D168-2024-ND-CP | clause | Phạt tiền từ 150.000 đồng đến 250.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây: |
| `Điều 9 khoản 2 điểm đ` (`168:A-9-K2-Pđ`) | D168-2024-ND-CP | point | Không chấp hành hiệu lệnh của đèn tín hiệu giao thông. |
| `Điều 7` (`168:A-7/title`) | D168-2024-ND-CP | article | Xử phạt, trừ điểm giấy phép lái của người điều khiển xe mô tô, xe gắn máy, các loại xe tương tự xe mô tô và các loại xe tương tự xe gắn máy vi phạm quy tắc giao thông đường bộ |
| `Điều 7 khoản 7` (`168:A-7-K7`) | D168-2024-ND-CP | clause | Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây: |
| `Điều 7 khoản 7 điểm c` (`168:A-7-K7-Pc`) | D168-2024-ND-CP | point | Không chấp hành hiệu lệnh của đèn tín hiệu giao thông; |

### 07H-L5-02

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 9 khoản 1` (`D151-2024-ND-CP-A-9-K1`) | D151-2024-ND-CP | clause | Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ được xây dựng thống nhất trên toàn quốc, dùng chung cho các cơ quan, tổ chức, cá nhân có thẩm quyền, trừ cơ sở dữ liệu liên quan đến lĩnh vực quốc phòng, an ninh. |
| `Điều 1` (`D236-2026-ND-CP-A-1`) | D236-2026-ND-CP | article | “1. Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ được xây dựng thống nhất trên toàn quốc, do lực lượng Cảnh sát giao thông quản lý, vận hành, khai thác, dùng chung cho các cơ quan, tổ chức, cá nhân có thẩm quyền, trừ cơ sở dữ liệu liên quan đến lĩnh vực quốc phòng, an ninh.”. |
| `Điều 27 khoản 3` (`D184-2025-ND-CP-A-27-K3`) | D184-2025-ND-CP | clause | Sửa đổi, bổ sung điểm a và điểm b khoản 3 Điều 10 như sau: “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh ngườ … |
| `Điều 2 khoản 2` (`D236-2026-ND-CP-A-2-K2`) | D236-2026-ND-CP | clause | Sửa đổi, bổ sung điểm a, điểm b, điểm c, điểm d khoản 3 như sau: “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ản … |
| `Điều 16 khoản 5` (`D236-2026-ND-CP-A-16-K5`) | D236-2026-ND-CP | clause | Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ quy định phân định thẩm quyền khi tổ chức chính quyền địa phương 02 cấp và sửa đổi, bổ sung một số điều của các Nghị định của Chính phủ trong lĩnh vực an ninh, trật tự. |
| `Điều 18 khoản 1` (`D236-2026-ND-CP-A-18-K1`) | D236-2026-ND-CP | clause | Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026. |
| `Điều 18 khoản 2` (`D236-2026-ND-CP-A-18-K2`) | D236-2026-ND-CP | clause | Quy định xây dựng Cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển tham gia giao thông tại Việt Nam; Cơ sở dữ liệu về đơn vị kinh doanh vận tải và phù hiệu xe kinh doanh vận tải tại khoản 2 Điều 2 Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2027. |
| `Điều 10 khoản 3 điểm a` (`D151-2024-ND-CP-A-10-K3-Pa`) | D151-2024-ND-CP | point | Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian đ … |
| `Điều 10 khoản 3 điểm b` (`D151-2024-ND-CP-A-10-K3-Pb`) | D151-2024-ND-CP | point | Bộ Giao thông vận tải có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây; Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an); Cơ … |
| `Điều 11 khoản 1` (`D151-2024-ND-CP-A-11-K1`) | D151-2024-ND-CP | clause | Thông tin về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng: |
| `Điều 12 khoản 2` (`D151-2024-ND-CP-A-12-K2`) | D151-2024-ND-CP | clause | Thông tin quy định tại khoản 6 Điều 11 của Nghị định này được thu thập từ: |
| `Điều 2 khoản 1` (`D236-2026-ND-CP-A-2-K1`) | D236-2026-ND-CP | clause | Sửa đổi, bổ sung khoản 1, khoản 2 như sau: “1. Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ được xây dựng phù hợp khung kiến trúc tổng thể quốc gia số, khung kiến trúc dữ liệu quốc gia, khung quản trị, quản lý dữ liệu quốc gia; tuân thủ các quy định pháp luật chuyên ngành có liên quan. 2. Bộ Công an có trách nhiệm xây dựng, quản lý Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ và các cơ sở dữ liệu ch … |
| `Điều 3 khoản 1` (`D236-2026-ND-CP-A-3-K1`) | D236-2026-ND-CP | clause | Sửa đổi, bổ sung khoản 1 như sau: “1. Thông tin về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng: a) Thông tin về chủ sở hữu xe cơ giới, xe máy chuyên dùng: Đối với cá nhân: họ, tên; ngày, tháng, năm sinh; giới tính; số định danh cá nhân; số điện thoại (nếu có); quốc tịch; nơi thường trú; nơi tạm trú, nơi ở hiện tại, địa chỉ đăng ký xe. Đối với tổ chức: tên tổ chức; tên người đại diện hợp pháp; địa chỉ; mã số thuế  … |
| `Điều 4 khoản 1` (`D236-2026-ND-CP-A-4-K1`) | D236-2026-ND-CP | clause | Sửa đổi, bổ sung điểm b, điểm c khoản 1 như sau: “b) Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng, Cơ sở dữ liệu thanh toán điện tử giao thông đường bộ do Bộ Xây dựng xây dựng, quản lý; c) Cơ sở dữ liệu quốc gia về tài chính; Cơ sở dữ liệu quốc gia về đăng ký doanh nghiệp;”. |
| `Điều 4 khoản 2` (`D236-2026-ND-CP-A-4-K2`) | D236-2026-ND-CP | clause | Sửa đổi, bổ sung điểm a khoản 2 như sau: “a) Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ cho người điều khiển xe máy chuyên dùng do Bộ Xây dựng quản lý;”. |
| `Điều 14 khoản 1` (`D151-2024-ND-CP-A-14-K1`) | D151-2024-ND-CP | clause | Việc kết nối, chia sẻ thông tin giữa Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ với các cơ sở dữ liệu chuyên ngành và các cơ sở dữ liệu khác được thực hiện theo quy định của Luật Trật tự, an toàn giao thông đường bộ và quy định của Chính phủ về quản lý, kết nối và chia sẻ dữ liệu số trong cơ quan nhà nước và các quy định khác có liên quan. |
| `Điều 5` (`D236-2026-ND-CP-A-5`) | D236-2026-ND-CP | article | “1. Việc kết nối, chia sẻ thông tin giữa Cơ sở dữ liệu về trật tự, an toàn giao thông đường bộ với các cơ sở dữ liệu chuyên ngành và các cơ sở dữ liệu khác được thực hiện theo quy định của Luật Trật tự, an toàn giao thông đường bộ và quy định của Chính phủ về quản lý, kết nối và chia sẻ dữ liệu số trong cơ quan nhà nước và các quy định khác có liên quan. Các bộ, ngành thực hiện kết nối, chia sẻ thông tin với Cơ sở dữ … |
| `Điều 27 khoản 6 điểm a` (`D184-2025-ND-CP-A-27-K6-Pa`) | D184-2025-ND-CP | point | Thay thế cụm từ “Bộ Giao thông vận tải” bằng cụm từ “Bộ Xây dựng” tại điểm g khoản 8 Điều 11, điểm b khoản 1 Điều 12, điểm a khoản 3, điểm b khoản 4 Điều 33, điểm d khoản 1, điểm b khoản 2, khoản 5, khoản 6 Điều 36; |
| `Điều 16 khoản 4` (`D236-2026-ND-CP-A-16-K4`) | D236-2026-ND-CP | clause | Bãi bỏ khoản 7 Điều 11, khoản 3 Điều 12, khoản 4 Điều 17, Điều 18, khoản 1, 3 và 6 Điều 25. |
| `Điều 18 khoản 3` (`D236-2026-ND-CP-A-18-K3`) | D236-2026-ND-CP | clause | Quy định nộp hồ sơ chấp thuận doanh nghiệp kinh doanh dịch vụ lữ hành quốc tế của Việt Nam được tổ chức cho người nước ngoài đưa xe cơ giới nước ngoài vào Việt Nam du lịch hoặc tổ chức, cá nhân đưa xe ô tô có tay lái ở bên phải vào tham gia giao thông tại Việt Nam không phải mục đích du lịch trên Cổng Dịch vụ công quốc gia, Ứng dụng định danh quốc gia tại Điều 12 Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7  … |
| `Điều 27 khoản 4` (`D184-2025-ND-CP-A-27-K4`) | D184-2025-ND-CP | clause | Sửa đổi, bổ sung khoản 2 Điều 12 như sau: “2. Thông tin quy định tại khoản 6 Điều 11 của Nghị định này được thu thập từ: a) Cơ sở dữ liệu về đào tạo lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về trật tự, an toàn giao thông đường bộ do Bộ Xây dựng quản lý; b) Cơ sở dữ liệu về sát hạch cấp giấy phép lái xe; c) Cơ sở dữ liệu quy định tại điểm a, điểm đ khoản 1 Điều này.”. |

### 07H-L6-01

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 6` (`168:A-6/title`) | D168-2024-ND-CP | article | Xử phạt, trừ điểm giấy phép lái xe của người điều khiển xe ô tô, xe chở người bốn bánh có gắn động cơ, xe chở hàng bốn bánh có gắn động cơ và các loại xe tương tự xe ô tô vi phạm quy tắc giao thông đường bộ |
| `Điều 6 khoản 9` (`168:A-6-K9`) | D168-2024-ND-CP | clause | Phạt tiền từ 18.000.000 đồng đến 20.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây: |
| `Điều 6 khoản 9 điểm b` (`168:A-6-K9-Pb`) | D168-2024-ND-CP | point | Không chấp hành hiệu lệnh của đèn tín hiệu giao thông; |

### 07H-L6-02

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 6` (`168:A-6/title`) | D168-2024-ND-CP | article | Xử phạt, trừ điểm giấy phép lái xe của người điều khiển xe ô tô, xe chở người bốn bánh có gắn động cơ, xe chở hàng bốn bánh có gắn động cơ và các loại xe tương tự xe ô tô vi phạm quy tắc giao thông đường bộ |
| `Điều 6 khoản 5` (`168:A-6-K5`) | D168-2024-ND-CP | clause | Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây: |
| `Điều 6 khoản 5 điểm đ` (`168:A-6-K5-Pđ`) | D168-2024-ND-CP | point | Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h; |

### 07Q-S01

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 27 khoản 3` (`D184-2025-ND-CP-A-27-K3`) | D184-2025-ND-CP | clause | Sửa đổi, bổ sung điểm a và điểm b khoản 3 Điều 10 như sau: “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh ngườ … |
| `Điều 10 khoản 3 điểm a` (`D151-2024-ND-CP-A-10-K3-Pa`) | D151-2024-ND-CP | point | Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian đ … |
| `Điều 10 khoản 3 điểm b` (`D151-2024-ND-CP-A-10-K3-Pb`) | D151-2024-ND-CP | point | Bộ Giao thông vận tải có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây; Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an); Cơ … |
| `Điều 28` (`D184-2025-ND-CP-A-28`) | D184-2025-ND-CP | article | 1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2025. 2. Điều 2 của Nghị định này hết hiệu lực kể từ ngày 01 tháng 3 năm 2027 trừ các trường hợp sau: a) Bộ Công an báo cáo Chính phủ đề xuất và được Quốc hội quyết định kéo dài thời gian áp dụng Điều này; b) Luật có quy định về thẩm quyền quy định tại Điều 2 của Nghị định này được thông qua kể từ ngày 01 tháng 7 năm 2025 và có hiệu lực trước ngày 01 tháng  … |
| `Điều 16 khoản 5` (`D236-2026-ND-CP-A-16-K5`) | D236-2026-ND-CP | clause | Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ quy định phân định thẩm quyền khi tổ chức chính quyền địa phương 02 cấp và sửa đổi, bổ sung một số điều của các Nghị định của Chính phủ trong lĩnh vực an ninh, trật tự. |
| `Điều 18 khoản 1` (`D236-2026-ND-CP-A-18-K1`) | D236-2026-ND-CP | clause | Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026. |

### 07Q-S02

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 10 khoản 3 điểm b` (`D151-2024-ND-CP-A-10-K3-Pb`) | D151-2024-ND-CP | point | Bộ Giao thông vận tải có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây; Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an); Cơ … |
| `Điều 27 khoản 3` (`D184-2025-ND-CP-A-27-K3`) | D184-2025-ND-CP | clause | Sửa đổi, bổ sung điểm a và điểm b khoản 3 Điều 10 như sau: “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh ngườ … |
| `Điều 16 khoản 5` (`D236-2026-ND-CP-A-16-K5`) | D236-2026-ND-CP | clause | Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ quy định phân định thẩm quyền khi tổ chức chính quyền địa phương 02 cấp và sửa đổi, bổ sung một số điều của các Nghị định của Chính phủ trong lĩnh vực an ninh, trật tự. |
| `Điều 2 khoản 2` (`D236-2026-ND-CP-A-2-K2`) | D236-2026-ND-CP | clause | Sửa đổi, bổ sung điểm a, điểm b, điểm c, điểm d khoản 3 như sau: “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ản … |
| `Điều 28` (`D184-2025-ND-CP-A-28`) | D184-2025-ND-CP | article | 1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2025. 2. Điều 2 của Nghị định này hết hiệu lực kể từ ngày 01 tháng 3 năm 2027 trừ các trường hợp sau: a) Bộ Công an báo cáo Chính phủ đề xuất và được Quốc hội quyết định kéo dài thời gian áp dụng Điều này; b) Luật có quy định về thẩm quyền quy định tại Điều 2 của Nghị định này được thông qua kể từ ngày 01 tháng 7 năm 2025 và có hiệu lực trước ngày 01 tháng  … |
| `Điều 18 khoản 1` (`D236-2026-ND-CP-A-18-K1`) | D236-2026-ND-CP | clause | Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026. |

### 07Q-S03

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 27 khoản 7 điểm a` (`D184-2025-ND-CP-A-27-K7-Pa`) | D184-2025-ND-CP | point | Bãi bỏ cụm từ “, Bộ Lao động - Thương binh và Xã hội” tại khoản 1 Điều 6; |
| `Điều 27 khoản 7 điểm b` (`D184-2025-ND-CP-A-27-K7-Pb`) | D184-2025-ND-CP | point | Bãi bỏ khoản 3 Điều 6 và Điều 8. |
| `Điều 27 khoản 7` (`D184-2025-ND-CP-A-27-K7`) | D184-2025-ND-CP | clause | Bãi bỏ một số quy định như sau: |
| `Điều 6 khoản 1` (`D151-2024-ND-CP-A-6-K1`) | D151-2024-ND-CP | clause | Bộ Công an chủ trì, phối hợp với Bộ Giáo dục và Đào tạo, Bộ Lao động - Thương binh và Xã hội xây dựng chương trình giảng dạy, tài liệu hướng dẫn thực hành kỹ năng lái xe gắn máy an toàn bảo đảm phù hợp với đối tượng, nội dung quy định tại Điều 5 của Nghị định này. |
| `Điều 6 khoản 3` (`D151-2024-ND-CP-A-6-K3`) | D151-2024-ND-CP | clause | Bộ Lao động - Thương binh và Xã hội chủ trì, chỉ đạo cơ quan quản lý cơ sở giáo dục nghề nghiệp chuẩn bị cơ sở vật chất, phương tiện xe gắn máy để phối hợp với lực lượng Cảnh sát giao thông tổ chức hướng dẫn kỹ năng lái xe gắn máy an toàn. |
| `Điều 8` (`D151-2024-ND-CP-A-8`) | D151-2024-ND-CP | article | 1. Bộ Lao động - Thương binh và Xã hội chủ trì, phối hợp với Bộ Công an, Bộ Giáo dục và Đào tạo tổ chức hoạt động dạy học kiến thức pháp luật về trật tự, an toàn giao thông đường bộ tại cơ sở giáo dục nghề nghiệp theo nội dung kiến thức quy định tại khoản 4 Điều 4 của Nghị định này. 2. Bộ Lao động - Thương binh và Xã hội chỉ đạo cơ sở giáo dục nghề nghiệp đưa nội dung chấp hành pháp luật về trật tự, an toàn giao thôn … |

### 07Q-S04

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 10 khoản 3 điểm b` (`D151-2024-ND-CP-A-10-K3-Pb`) | D151-2024-ND-CP | point | Bộ Giao thông vận tải có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây; Cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng (trừ xe quân sự, xe công an); Cơ sở dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật về giao thông đường bộ (trừ dữ liệu về đào tạo, sát hạch, cấp giấy phép lái xe, chứng chỉ bồi dưỡng kiến thức pháp luật của lực lượng quân đội, công an); Cơ … |
| `Điều 38 khoản 1` (`D151-2024-ND-CP-A-38-K1`) | D151-2024-ND-CP | clause | Nghị định này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2025. |
| `Điều 28` (`D184-2025-ND-CP-A-28`) | D184-2025-ND-CP | article | 1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2025. 2. Điều 2 của Nghị định này hết hiệu lực kể từ ngày 01 tháng 3 năm 2027 trừ các trường hợp sau: a) Bộ Công an báo cáo Chính phủ đề xuất và được Quốc hội quyết định kéo dài thời gian áp dụng Điều này; b) Luật có quy định về thẩm quyền quy định tại Điều 2 của Nghị định này được thông qua kể từ ngày 01 tháng 7 năm 2025 và có hiệu lực trước ngày 01 tháng  … |

### 07Q-S05

| Mã điều/khoản | Văn bản | Loại | Trích đoạn |
|---|---|---|---|
| `Điều 10 khoản 3 điểm a` (`D151-2024-ND-CP-A-10-K3-Pa`) | D151-2024-ND-CP | point | Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh người lái xe (trừ xe quân sự); Cơ sở dữ liệu về quản lý thời gian đ … |
| `Điều 27 khoản 3` (`D184-2025-ND-CP-A-27-K3`) | D184-2025-ND-CP | clause | Sửa đổi, bổ sung điểm a và điểm b khoản 3 Điều 10 như sau: “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ảnh ngườ … |
| `Điều 2 khoản 2` (`D236-2026-ND-CP-A-2-K2`) | D236-2026-ND-CP | clause | Sửa đổi, bổ sung điểm a, điểm b, điểm c, điểm d khoản 3 như sau: “a) Bộ Công an có trách nhiệm xây dựng, quản lý cơ sở dữ liệu sau đây: Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng (trừ xe quân sự); Cơ sở dữ liệu về xử lý vi phạm hành chính về trật tự, an toàn giao thông đường bộ; Cơ sở dữ liệu về tai nạn giao thông đường bộ; Cơ sở dữ liệu về hành trình của phương tiện giao thông đường bộ, hình ản … |
| `Điều 16 khoản 5` (`D236-2026-ND-CP-A-16-K5`) | D236-2026-ND-CP | clause | Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ quy định phân định thẩm quyền khi tổ chức chính quyền địa phương 02 cấp và sửa đổi, bổ sung một số điều của các Nghị định của Chính phủ trong lĩnh vực an ninh, trật tự. |
| `Điều 18 khoản 1` (`D236-2026-ND-CP-A-18-K1`) | D236-2026-ND-CP | clause | Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026. |
| `Điều 18 khoản 2` (`D236-2026-ND-CP-A-18-K2`) | D236-2026-ND-CP | clause | Quy định xây dựng Cơ sở dữ liệu về xe cơ giới nước ngoài do người nước ngoài điều khiển tham gia giao thông tại Việt Nam; Cơ sở dữ liệu về đơn vị kinh doanh vận tải và phù hiệu xe kinh doanh vận tải tại khoản 2 Điều 2 Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2027. |
| `Điều 11 khoản 1` (`D151-2024-ND-CP-A-11-K1`) | D151-2024-ND-CP | clause | Thông tin về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng: |
| `Điều 3 khoản 1` (`D236-2026-ND-CP-A-3-K1`) | D236-2026-ND-CP | clause | Sửa đổi, bổ sung khoản 1 như sau: “1. Thông tin về đăng ký, quản lý xe cơ giới, xe máy chuyên dùng: a) Thông tin về chủ sở hữu xe cơ giới, xe máy chuyên dùng: Đối với cá nhân: họ, tên; ngày, tháng, năm sinh; giới tính; số định danh cá nhân; số điện thoại (nếu có); quốc tịch; nơi thường trú; nơi tạm trú, nơi ở hiện tại, địa chỉ đăng ký xe. Đối với tổ chức: tên tổ chức; tên người đại diện hợp pháp; địa chỉ; mã số thuế  … |
| `Điều 28` (`D184-2025-ND-CP-A-28`) | D184-2025-ND-CP | article | 1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2025. 2. Điều 2 của Nghị định này hết hiệu lực kể từ ngày 01 tháng 3 năm 2027 trừ các trường hợp sau: a) Bộ Công an báo cáo Chính phủ đề xuất và được Quốc hội quyết định kéo dài thời gian áp dụng Điều này; b) Luật có quy định về thẩm quyền quy định tại Điều 2 của Nghị định này được thông qua kể từ ngày 01 tháng 7 năm 2025 và có hiệu lực trước ngày 01 tháng  … |
