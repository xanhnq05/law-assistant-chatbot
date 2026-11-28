# Regression & Replay Evaluation Cases (Separated from Golden Dataset v1)

Thư mục này dành cho các bộ fixture replay / hồi quy kỹ thuật (ví dụ: bộ 6 case replay B2–B5 hoặc bộ kịch bản kiểm thử hồi quy tách riêng).

**Quy tắc tách biệt:**
- Không gộp fixture replay hoặc test regression vào `evaluation/golden/v1/` (`07K4-golden-13-v1`).
- Các unit/regression test hiện tại của dịch vụ tiếp tục chạy qua `pytest` trong `backend/services/*/tests/`.
