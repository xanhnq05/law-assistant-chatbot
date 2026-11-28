# Trợ Lý Pháp Luật

Chatbot pháp luật giao thông Việt Nam do một người phát triển toàn bộ B1–B8. Bản này chạy demo localhost bằng Docker Compose. Bộ văn bản phục vụ demo gồm NĐ151, NĐ168, NĐ184 và NĐ236 đã có trong các kho kết nối.

## Khởi chạy

1. Cài Git và Docker Desktop ở chế độ Linux containers. Clone repo và mở PowerShell ở thư mục dự án.
2. Tạo backend/.env từ backend/.env.example trong lần thiết lập đầu. Điền cấu hình MongoDB, Neo4j, Pinecone, Supabase, Groq, JWT và Google OAuth của môi trường demo. Compose truyền cùng backend/.env cho bốn dịch vụ backend. Dùng index và graph đã có dữ liệu để thử chat.
3. Chạy các lệnh sau từ thư mục dự án.

    Copy-Item backend/.env.example backend/.env
    docker compose config --quiet
    docker compose up -d --build --wait
    docker compose ps

Chỉ chạy lệnh Copy-Item khi chưa có backend/.env. Frontend, Admin và các cổng backend chỉ publish trên IPv4 loopback. Chạy docker compose down để dừng demo.

- **User Chat** tại http://localhost:8080. Đăng nhập bằng Google. Callback đang dùng cho demo là http://localhost:8001/auth/google/callback. Google Cloud Console cần đăng ký đúng URI này cho OAuth client sử dụng. Nếu đã đăng ký và hoạt động, giữ nguyên cấu hình hiện tại.
- **Admin** tại http://localhost:5174. Profile demo mặc định dùng admin/admin khi DEMO_ADMIN_LOGIN_ENABLED=true và APP_ENV=local. Admin quản lý tài liệu tại /upload.
- **Backend health** tại các cổng localhost 8001 (Auth), 8002 (Chat), 8003 (RAG) và 8004 (Document). Gateway health tại http://localhost:8080/healthz.

B6 dùng openai/gpt-oss-120b. B8 dùng openai/gpt-oss-20b, hỗ trợ gửi gợi ý ngay hoặc chỉ điền nháp. B7 đang OFF trong Compose. Giao diện hiển thị trạng thái chưa kiểm chứng. Demo phụ thuộc cấu hình cloud đã cấp và hạn mức Groq.

## Chạy kiểm tra offline

Các verifier sau chạy bằng Python 3.12 và không gọi LLM.

    python evaluation/golden/scripts/verify.py
    python evaluation/golden/scripts/verify_v2.py
    python evaluation/scripts/g4q/test_golden_v2_loader_scorer.py

Kiểm tra checksum B8 bằng sha256sum -c SHA256SUMS.txt từ evaluation/b8 trong Git Bash hoặc Linux. G4Q scorer dùng fixture compact có checksum trong repo. Có thể truyền --corpus-units với một snapshot đã xác minh.

Hai image Docker có pytest. Chạy pytest tests từ thư mục dịch vụ tương ứng trong container Linux với network none, mount backend/services read-only để giữ đường dẫn giữa các fixture. RAG dùng sibling Document Service và release-runner cho contract tests. Trong môi trường test riêng của RAG, bổ sung phần phụ thuộc của Document Service mà image RAG không cung cấp: supabase, python-multipart, PyJWT, PyMuPDF, python-docx, jsonschema. Mount thư mục thư viện test read-only và thêm vào PYTHONPATH. Dùng hai lockfile npm để build User và Admin bằng Dockerfile tương ứng.

## Demo import tài liệu

Bốn tệp DOC mẫu nằm trong backend/services/document-service/doc_to_test. Document Service trong Docker có LibreOffice để chuyển DOC trước khi phân tích. Mở Admin, điền metadata tài liệu, chọn tệp và theo dõi kết quả đọc lại. Demo import ghi vào các backend đã cấu hình, do đó chỉ bật DEMO_IMPORT_ENABLED và các tùy chọn import khi chủ môi trường muốn thực hiện lượt import. Chat demo dùng corpus đã có và chạy với import tắt.
