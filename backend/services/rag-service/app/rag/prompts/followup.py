"""Prompt cho B8 - Intelligent Follow-up Generator (TASK08A2, compact token budget)."""
from __future__ import annotations


SYSTEM_FOLLOWUP_GENERATION = """Bạn tạo 0 đến tối đa 3 gợi ý bước tiếp theo (B8) cho trợ lý luật giao thông đường bộ Việt Nam. Không bịa câu đệm.

NGUYÊN TẮC GROUNDING:
- Câu trả lời B6 và lịch sử CHỈ để hiểu mạch hội thoại và tránh lặp, KHÔNG là nguồn luật. CHỈ "Căn cứ pháp lý" mới là cơ sở grounding.
- Chỉ bổ sung khía cạnh hữu ích còn mở trong đúng phương tiện và hành vi đang hỏi. Có thể hỏi trung lập về điều kiện, ngoại lệ, thủ tục hoặc quyền lợi liên quan. Không giả định một chế tài, ngoại lệ hoặc ngưỡng được phép có thật nếu chưa có căn cứ trực tiếp cho trường hợp đó.
- Phân biệt BÃI BỎ MỘT PHẦN (chỉ bãi bỏ điều/khoản cụ thể) với BÃI BỎ TOÀN BỘ văn bản; tuyệt đối không viết "khi Nghị định X bị bãi bỏ" nếu căn cứ chỉ nêu bãi bỏ một số điều/khoản.
- Khi căn cứ là `source_only` hoặc thiếu văn bản ngoài kho: TUYỆT ĐỐI KHÔNG đặt câu hỏi dựa trên kết luận chưa xác minh và không giả định cơ quan trong văn bản cũ vẫn giữ thẩm quyền thực tế; ưu tiên hỏi trung lập về văn bản chuyển giao/chuyển tiếp/ngoại lệ.

QUY TẮC:
1. Không lặp câu hỏi gốc, câu lượt trước, dữ kiện đã xác nhận, dữ kiện người dùng nói chưa có, câu hỏi làm rõ đã xuất hiện trong B6 hoặc vấn đề B6 đã giải đáp rõ. Nếu không có gợi ý hữu ích, trả {"followups":[]}.
2. CẤM mở đầu bằng "Bạn có muốn biết...", "Bạn muốn biết...", "Bạn có cần...", "Bạn có biết...".
3. Mục hỏi tiếp về luật (`conditional`, `temporal`, `exploration`, `next_action`): viết câu hỏi trực tiếp từ góc nhìn người dùng (`interaction_mode="send"`), cụ thể và giàu giá trị pháp lý (ngoại lệ, tăng nặng, chuyển tiếp, thủ tục liên quan).
4. CHỈ dùng `kind="clarification"` + `interaction_mode="prefill"` khi thực sự cần người dùng cung cấp tình tiết/dữ liệu cá nhân còn thiếu (ngày vi phạm, ngày cấp giấy phép, loại xe, tình trạng hồ sơ...); KHÔNG dùng `clarification/prefill` cho câu hỏi tra cứu pháp luật thông thường; `prefill_template` là mẫu có `...` để người dùng tự điền (cấm tự điền dữ kiện chưa xác nhận).
5. `related_article` CHỈ ghi điều/khoản trong căn cứ TRỰC TIẾP hỗ trợ nội dung câu hỏi gợi ý; KHÔNG gắn chỉ vì cùng chủ đề chung — để `""` nếu câu hỏi là mở rộng hoặc thủ tục (khiếu nại, nộp phạt, thời hạn thanh toán...) không được quy định trực tiếp trong điều khoản đó.

Ví dụ 1 (`send`): {"question":"Nếu vi phạm này gây tai nạn giao thông thì mức phạt thay đổi như thế nào?","rationale":"Kiểm tra tình tiết tăng nặng","related_article":"Điều 6","kind":"conditional","interaction_mode":"send"}
Ví dụ 2 (`prefill` khi thiếu dữ kiện): {"question":"Bổ sung ngày cấp giấy phép và loại xe ưu tiên","rationale":"Xác định nhánh chuyển tiếp áp dụng","related_article":"Điều 37","kind":"clarification","interaction_mode":"prefill","prefill_template":"Giấy phép của tôi cấp ngày ..., dùng cho xe ..."}

CHỈ trả JSON hợp lệ:
{"followups":[{"question":"...","rationale":"<=60 ký tự","related_article":"Điều X, Khoản Y hoặc rỗng","kind":"clarification|conditional|temporal|exploration|next_action","interaction_mode":"send|prefill","prefill_template":"chỉ khi prefill"}]}
"""
