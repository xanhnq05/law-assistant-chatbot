# Trợ lý pháp luật giao thông đường bộ

Ứng dụng tra cứu quy định giao thông đường bộ Việt Nam. B1 nạp ngữ cảnh hội thoại. B2 làm rõ câu hỏi và dữ kiện. B3 tạo embedding. B4 truy xuất bằng Pinecone vector search và Neo4j knowledge graph. B5 chọn căn cứ. B6 dùng Groq để tạo câu trả lời hoặc dùng renderer có kiểm soát. B7 xác minh thử nghiệm. B8 gợi ý câu hỏi tiếp theo. MongoDB lưu hội thoại và metadata. Supabase Storage lưu văn bản gốc, canonical đã cấu trúc và quan hệ pháp lý.

## Thiết lập demo localhost

1. Cài Git và Docker Desktop ở chế độ Linux containers. Mở PowerShell ở thư mục gốc repo đã clone. Docker cần truy cập được registry, nơi tải embedding model và các dịch vụ đã cấu hình.
2. Tạo `backend/.env` từ [mẫu backend](backend/.env.example) nếu máy chưa có file. Điền cấu hình do chủ môi trường cung cấp cho MongoDB, Neo4j, Pinecone, Supabase Storage, Groq, JWT và Google OAuth nếu cần đăng nhập User. Docker Compose dùng chung file này cho bốn dịch vụ backend.
3. Dùng Neo4j, Pinecone và bucket đã có corpus demo. Kiểm tra đúng database, index, namespace và bucket trước khi khởi động. Compose không tạo các kho cloud hoặc nhập văn bản. Phục hồi manifest và bốn snapshot theo [hướng dẫn provenance](docs/source-provenance.md).
4. Khởi động và kiểm tra Compose.

```powershell
if (-not (Test-Path -LiteralPath 'backend/.env')) {
    Copy-Item -LiteralPath 'backend/.env.example' -Destination 'backend/.env'
}
# Điền backend/.env và phục hồi snapshot trước khi chạy các lệnh dưới.
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
```

- **User Chat** tại [localhost:8080](http://localhost:8080). Nginx chuyển tiếp cùng origin đến các route `/auth/`, `/chats/`, `/api/chat` và `/rag/`. Đăng nhập Google OAuth bằng canonical origin `http://localhost:8080`. Đăng ký origin này và redirect URI `http://localhost:8080/auth/google/callback` trong OAuth client. Khi mở từ `127.0.0.1:8080`, luồng đăng nhập chuyển về origin canonical trước khi tạo OAuth state.
- **Admin Portal** tại [localhost:5174](http://localhost:5174). Admin dùng xác thực demo localhost khi `DEMO_ADMIN_LOGIN_ENABLED=true` và `APP_ENV=local`. Sử dụng thông tin đăng nhập demo theo hướng dẫn của chủ môi trường. Route kiểm tra môi trường và Host, còn tài khoản phải được nhận diện đúng là tài khoản demo. Quản lý văn bản tại `/upload`.
- **Health** tại [localhost:8080/healthz](http://localhost:8080/healthz) và [localhost:8080/rag/](http://localhost:8080/rag/). Các cổng debug 8001–8004 và hai cổng giao diện chỉ publish trên loopback IPv4 và IPv6. Dùng `docker compose stop` khi muốn dừng và giữ container cho lần bật lại.

Khi phát triển ngoài Docker, User Vite thường chạy ở `localhost:5173` và Admin Vite ở `localhost:5174`. Dùng Node.js theo Dockerfile của từng app và chạy `npm ci` theo lockfile tương ứng. Chọn chế độ direct-service và điền các biến `VITE_*` phù hợp. [Mẫu cấu hình User Vite](frontend/.env.example)

## Luồng demo

- User có thể tạo hội thoại, đọc lại lịch sử, nhận câu hỏi tiếp nối theo ngữ cảnh và xem đoạn nguồn qua citation preview. Khi hết hạn mức Groq, giao diện hiển thị lỗi có cấu trúc. Retry giữ cùng `message_id` cho chính câu hỏi đó.
- Admin có thể xem danh sách văn bản, đọc cây Chương/Điều/Khoản/Điểm, xem lịch sử pháp lý có căn cứ, tải bản gốc và quản lý cấu hình B7. Phần upload/import chỉ dành cho môi trường được phép ghi. Demo chat dùng corpus đang phục vụ với import tắt.
- B7 **OFF** theo mặc định của Compose, B8 **ON**, reranker **OFF**, publication catalog **OFF**. Admin đổi B7 trong Settings qua `GET/PUT /admin/settings/verification`. Thay đổi áp dụng cho request mới trong cùng RAG process. Restart đưa B7 về giá trị khởi động. Để giữ demo mặc định, kết thúc thử nghiệm với B7 OFF.
- Cấu hình mặc định dùng `openai/gpt-oss-120b` cho B6 và `openai/gpt-oss-20b` cho B8. Tạo lại container RAG có thể phải tải lại cùng embedding model nếu container mới chưa có cache.

## Kiểm tra và giới hạn

Các verifier offline chạy bằng Python 3.12. Các lệnh dưới kiểm tra artifact hoặc contract, không chạy benchmark live.

```powershell
python evaluation/golden/scripts/verify.py
python evaluation/golden/scripts/verify_v2.py
python evaluation/scripts/g4q/test_golden_v2_loader_scorer.py
```

Chạy pytest từ thư mục service trong môi trường offline. Fixture RAG cross-service cần cả source Document Service, release-runner, dữ liệu `evaluation/` và dependency Document Service tương ứng. Xem [paired B7 runner](evaluation/scripts/b7/README_PAIRED_RUNNER.md) cho quy trình evaluation riêng. FINAL-QA ghi 2.096 pytest PASS và 2 XFAIL có sẵn, cộng một kiểm tra E2E tất định PASS. Kết quả này đo regression của phần mềm. Full Golden benchmark chưa chạy trong FINAL-QA.

- Corpus demo chỉ gồm NĐ151, NĐ168, NĐ184 và NĐ236. Luật 36 và VBHN đang để ngoài corpus phục vụ. Applicability cấp điều khoản và bao phủ các căn cứ dẫn chiếu vẫn có giới hạn.
- Có câu hỏi thiếu chế tài bổ sung trong tập evidence, như ca vượt 12 km/h. Ca ngoài phạm vi có thể bị từ chối nhưng vẫn kèm nguồn hoặc gợi ý thừa khi classifier chọn nhánh hội thoại.
- Source `VERIFIED` xác nhận đoạn trích khớp snapshot được pin. Phạm vi hiệu lực, mức phù hợp với câu hỏi và việc xác minh câu trả lời được đánh giá riêng.
- B7 là thử nghiệm. B7 override và cooldown Groq đều nằm trong process và mất khi restart RAG. Lịch sử đã lưu giữ nguyên metadata ở thời điểm trả lời.
- Các bản DOC trong `backend/services/document-service/doc_to_test/` dùng cho kiểm tra parser hoặc demo import được phép riêng. Image Document Service có LibreOffice để đọc định dạng DOC.
