# Khôi phục nguồn đã pin cho demo

Docker Compose mount `backend/services/rag-service/runtime-data/source-artifacts/` vào `/srv/rag-source-artifacts` ở chế độ chỉ đọc. Mặc định `RAG_SOURCE_ARTIFACT_MANIFEST` trỏ tới `/srv/rag-source-artifacts/manifest.json`. Snapshot và manifest thuộc dữ liệu runtime local, được Git ignore. Khôi phục trước khi chạy RAG trên máy đích. Giữ nguyên mount khi stack hiện tại đang phục vụ.

## Chọn nguồn khôi phục

1. Ưu tiên bản sao qua kênh nội bộ được phép từ một deployment đã xác minh DATA02C. Sao chép cả cây con `source-artifacts/`, giữ đường dẫn tương đối và nguyên bytes.
2. Nếu không có bản sao, nhờ người có quyền Storage đọc bốn đối tượng serving `<document-id>/structured/law.json` trong bucket legal documents của môi trường demo. Dùng quyền chỉ đọc hoặc bản export đã xác minh. Lưu mỗi đối tượng vào `<document-id>/<normalized-sha256>.json` theo danh sách dưới.
3. Lưu manifest dưới tên `manifest.json` ở gốc `source-artifacts/`. Khi chép thủ công từ tài liệu, dùng JSON UTF-8 không BOM. Trường `source_artifact` là định danh đối tượng Storage.

D151 có hash audit revision khác serving hash. Chọn đúng serving object. Bản gốc DOC, relationship artifact và snapshot của revision khác không thay được `law.json`. Giữ revision ID hoặc version ở trạng thái trống khi canonical legacy chưa có dữ liệu đó. Nếu owner, identity, raw SHA-256 hoặc normalized SHA-256 không khớp, dừng và lấy lại bản đúng từ chủ môi trường. Giữ nguyên expected hash. Quy trình này chỉ đọc nguồn và khôi phục file local, không ghi MongoDB, Pinecone hoặc Neo4j.

## Các pin của bản demo

Các đường dẫn file snapshot bên dưới tính từ gốc `source-artifacts/`. Bản manifest được triển khai ở DATA02C có raw SHA-256 `baa138765b5956e16d54183868c1a1b8442e379b0724328654628c5fdedbc587`. Khi tạo lại đúng JSON với định dạng khác, raw SHA của manifest có thể khác. Giá trị trong từng entry và bytes của snapshot cần khớp pin.

```json
{
  "D151-2024-ND-CP": {
    "path": "D151-2024-ND-CP/edcfb21c4cfa932c7bacd95d20574d3dfa6546bdcbc762bfb56a4d17d6a0a995.json",
    "source_json_sha256": "edcfb21c4cfa932c7bacd95d20574d3dfa6546bdcbc762bfb56a4d17d6a0a995",
    "source_artifact": "D151-2024-ND-CP/structured/law.json"
  },
  "D168-2024-ND-CP": {
    "path": "D168-2024-ND-CP/c3fff5e6790a835c91dcf04e6d2c125ad0d6233dc61fe9b466e099633f510a9d.json",
    "source_json_sha256": "c3fff5e6790a835c91dcf04e6d2c125ad0d6233dc61fe9b466e099633f510a9d",
    "source_artifact": "D168-2024-ND-CP/structured/law.json"
  },
  "D184-2025-ND-CP": {
    "path": "D184-2025-ND-CP/40e80b7598ed285bda09b16dfa92be98695b68e6072dbd65b4357e85c9f1a88f.json",
    "source_json_sha256": "40e80b7598ed285bda09b16dfa92be98695b68e6072dbd65b4357e85c9f1a88f",
    "source_artifact": "D184-2025-ND-CP/structured/law.json"
  },
  "D236-2026-ND-CP": {
    "path": "D236-2026-ND-CP/1a6718253c8602113e5a6f7211803bc38700a061440daf3268376ef2133ac33d.json",
    "source_json_sha256": "1a6718253c8602113e5a6f7211803bc38700a061440daf3268376ef2133ac33d",
    "source_artifact": "D236-2026-ND-CP/structured/law.json"
  }
}
```

Sau khi chạy Compose trên máy đích, kiểm tra các snapshot bằng loader hiện có. Lệnh dùng Python trong container, không gọi Groq và không tạo embedding.

```powershell
@'
import hashlib
import json
import os
from pathlib import Path
from app.rag.provenance import _load

expected = {
    "D151-2024-ND-CP": (
        "edcfb21c4cfa932c7bacd95d20574d3dfa6546bdcbc762bfb56a4d17d6a0a995",
        "5c1abdb6f4281f72870e9b8af37e4dc1175b3d76c1d69b69d77a1aa5750d8a66",
    ),
    "D168-2024-ND-CP": (
        "c3fff5e6790a835c91dcf04e6d2c125ad0d6233dc61fe9b466e099633f510a9d",
        "63d3e7b9bba8cf81d20440a8e5a0b4894d003d1df9fe1c90d9becb0cdbb730be",
    ),
    "D184-2025-ND-CP": (
        "40e80b7598ed285bda09b16dfa92be98695b68e6072dbd65b4357e85c9f1a88f",
        "2c88317a0aa9633df8f191028acd34ebb596da64287c01c0af496e4234506712",
    ),
    "D236-2026-ND-CP": (
        "1a6718253c8602113e5a6f7211803bc38700a061440daf3268376ef2133ac33d",
        "a260d0df47f64217b0aa97a22b078fc592314de539cc90ffe702d8b1557edf92",
    ),
}
path = Path(os.environ["RAG_SOURCE_ARTIFACT_MANIFEST"])
entries = json.loads(path.read_bytes())
assert set(entries) == set(expected)
for owner, (normalized_sha, raw_sha) in expected.items():
    entry = entries[owner]
    assert entry["path"] == f"{owner}/{normalized_sha}.json", owner
    assert entry["source_artifact"] == f"{owner}/structured/law.json", owner
    payload = (path.parent / entry["path"]).read_bytes()
    assert hashlib.sha256(payload).hexdigest() == raw_sha, owner
    document, nodes, normalized, _ = _load(owner, entries, path.parent)
    assert document["id"] == owner and normalized == normalized_sha, owner
    print(owner, "pin OK", len(nodes))
'@ | docker compose exec -T rag-service python -
```

Loader và pin được đối chiếu trên deployment hiện tại. Fresh clone ở máy khác vẫn cần credential được cấp và các backend cloud có corpus khớp. Chất lượng câu trả lời, B7 và hiệu lực pháp lý được kiểm tra độc lập với provenance.
