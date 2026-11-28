# b2_b5_test — Offline regression tests và API harness

Test E2E cho pipeline RAG chạy qua API thật (`POST /api/chat` của rag-service port 8003).
Output là `LegalContext` rút gọn (5 contract B5 + echo B2 + sources + answer ngắn) để đối chiếu
trực quan với `expected_contracts/T*.json`.

Ngoài harness Postman, thư mục này có regression tests tự động dùng mocks.
Các test yêu cầu hành vi đúng, không dùng `xfail` để che lỗi.
Sau đợt sửa B2–B5, cả 29 regression cases đã PASS offline; xem
[FIX_RESULTS.md](FIX_RESULTS.md) để đối chiếu diff, evidence/IDs và rủi ro.

## Chạy regression tests offline

Từ `backend/services/rag-service`:

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python -m pytest tests/b2_b5_test -c tests/pytest.ini -p no:cacheprovider -q --tb=short
```

Không cần khởi động API, Pinecone, Neo4j, MongoDB hoặc tải embedding model.
Fixture chặn kết nối mạng, tắt tracing/model downloads và mock memory/B6.
Một lần thử kết nối vẫn làm test lỗi dù application bắt và nuốt exception.

| File | Nội dung kiểm tra |
|---|---|
| `test_query_regressions.py` | B2 chỉ chạy một lần, query/history nhất quán, B5 echo đúng text B3; tái dùng input T15/T22 |
| `test_retrieval_regressions.py` | Lexical-only candidates, Pinecone candidate budget, text khi enrichment lỗi/miss |
| `test_expansion_regressions.py` | Parent/down/sibling text, Article/Clause/Point, hierarchy và các anchor nguồn |
| `test_pruning_regressions.py` | Khoản/Điểm được tham chiếu, phân biệt Document, truy vết IDs bị loại |
| `test_legal_context_regressions.py` | Raw Article tail, Points trong content, cap/format, rerank, dedup, citation/source mapping |

Expected/actual của từng test được in trong assertion và có trong
[REGRESSION_RESULTS.md](REGRESSION_RESULTS.md) (baseline trước sửa),
[FIX_RESULTS.md](FIX_RESULTS.md) (sau sửa). Có thể xuất JUnit bằng:

```powershell
python -m pytest tests/b2_b5_test -c tests/pytest.ini -p no:cacheprovider -q --tb=short -o junit_family=xunit1 --junitxml="$env:TEMP/rag-b2-b5-regression-results.xml"
```

Text `SYNTHETIC_*` chỉ là marker kiểm tra tính toàn vẹn, không phải trích dẫn luật.
Mock Neo4j định tuyến query theo ID và chỉ trả các alias mà query yêu cầu;
không giả lập một Cypher engine. Bộ này kiểm tra Python call flow và contract,
không xác nhận cú pháp Cypher hay dữ liệu trong DB thật.

## Cấu trúc

```
tests/b2_b5_test/
├── harness.py              # server + loader testcase cho Postman
├── conftest.py             # fixture chặn mạng và mocks
├── _support.py             # synthetic evidence + mock Pinecone/Neo4j
├── test_*_regressions.py    # regression tests tự động
├── REGRESSION_RESULTS.md   # kết quả expected/actual
├── expected_contracts/     # 25 file JSON: vừa là INPUT, vừa là EXPECTED
│   ├── T01.json
│   ├── ...
│   └── T25.json
├── __init__.py
└── README.md
```

**Nguồn dữ liệu cho harness Postman:** `expected_contracts/T*.json`.
`harness.py` đọc trực tiếp từ đây lúc khởi động → không còn file `test_inputs.py`
riêng để phải đồng bộ thủ công.

Mỗi file `Txx.json` có cấu trúc:

```json
{
  "testcase_id": "T01",
  "description": "Phạt xe máy không nhường đường (Điều 6, Khoản 4)",
  "tags": ["penalty", "xe-may"],
  "input_payload": { "question": "...", "top_k": 5, "verify": false },
  "expected": {
    "B2_echo": { "intent": "...", "history_dependent": null, "missing_facts": [], "legal_domain_hint": null },
    "retrieval_policy": { "intensity": "...", "expansion": "...", "filters": { "require_active": true, "document_type": "..." } },
    "B5_contract_5_fields": { "1_request_intent": "...", "2_evidence_min": 3, "3_citation_min": 3, "4_hierarchy_expanded": null, "5_formatted_context_min_chars": 10000 },
    "must_contain_citation": ["Điều 6"],
    "expansion_kinds_must_appear": ["anchor"]
  }
}
```

> `tags` là **nhãn phân loại test do người viết test gắn tay** (không phải hệ thống sinh ra).
> Thứ hệ thống **tự sinh** mỗi khi có câu hỏi là `B2_echo.key_legal_terms`,
> `B2_echo.legal_domain` và `B2_echo.intent` (sinh ở B2 Cleaner bằng LLM).

---

## Chạy

> Lệnh dưới đây viết cho **Windows CMD**. Bản PowerShell ở [cuối file](#phụ-lục-lệnh-tương-đương-cho-powershell).

### Cách nhanh nhất — launcher script

```cmd
cd /d h:\Python\tro_ly_luat\backend\services\rag-service
run_local.bat
```

Mở cả rag-service (8003) + harness (8099) trong 2 cửa sổ CMD, **log ghi tự động vào
`backend/services/rag-service/runtime-logs/`** (không văng ra `backend/`).

```cmd
run_local.bat rag       :: chỉ rag-service
run_local.bat harness   :: chỉ test harness
```

### Terminal 1 — rag-service (port 8003)

```cmd
cd /d h:\Python\tro_ly_luat\backend\services\rag-service
chcp 65001
set PYTHONIOENCODING=utf-8
set PYTHONPATH=%CD%
python -m uvicorn app.main:app --host 0.0.0.0 --port 8003
```

Không cần load `.env` thủ công — `app/core/config.py` tự gọi `load_dotenv()`.

Kiểm tra: `curl http://localhost:8003/` → `{"status":"ok",...}`

### Terminal 2 — test harness (port 8099)

```cmd
cd /d h:\Python\tro_ly_luat\backend\services\rag-service
set PYTHONIOENCODING=utf-8
python tests\b2_b5_test\harness.py
```

Output:
```
B2-B5 Test Harness
==============================================================
  rag-service URL : http://localhost:8003
  rag endpoint    : http://localhost:8003/api/chat
  test port       : 8099
  testcases       : 25
  cases source    : ...\tests\b2_b5_test\expected_contracts
```

### Về log & output

| Loại | Đường dẫn | Ghi bởi |
|---|---|---|
| Log runtime | `backend/services/rag-service/runtime-logs/*.log` `*.err` | `run_local.bat` (redirect stdout/stderr) |
| `.coverage` | `backend/services/rag-service/.coverage` | pytest |
| Output debug curl | bất kỳ đâu — nên dùng `tests/b2_b5_test/_out/` | bạn tự (`curl -o`) |

`runtime-logs/`, `*.log`, `*.err` đã được `.gitignore` (cả `.gitignore` gốc và
`.gitignore` của rag-service) → không bao giờ commit nhầm.

---

## API cho Postman

Base URL: `http://localhost:8099`

| Method | Path | Mô tả |
|---|---|---|
| GET | `/` | Health check + index endpoint |
| GET | `/cases` | Danh sách 25 testcase (id, description, tags, payload, expected) |
| GET | `/expected/{id}` | Expected contract của 1 testcase (vd `/expected/T01`) |
| GET | `/test/{id}` | Chạy 1 testcase với payload mặc định |
| POST | `/test/{id}` | Chạy 1 testcase + override body |
| POST | `/test_all_cases` | Chạy lần lượt toàn bộ testcase |
| POST | `/question` | Chạy câu hỏi tuỳ ý |

### 1) `GET /cases`

Xem toàn bộ testcase + payload sẵn sàng để gửi. Response:

```json
{
  "rag_url": "http://localhost:8003",
  "count": 25,
  "cases": [
    {
      "id": "T01",
      "description": "Phạt xe máy không nhường đường (Điều 6, Khoản 4)",
      "tags": ["penalty", "xe-may"],
      "has_history": false,
      "payload": { "question": "...", "top_k": 5, "verify": false },
      "expected_contract_file": "expected_contracts/T01.json",
      "expected": { "B2_echo": {...}, "retrieval_policy": {...}, "B5_contract_5_fields": {...} }
    }
  ]
}
```

### 2) `POST /test/{id}` — chạy 1 testcase

Body **optional**, dùng để override (chỉ nhận `question`, `top_k`, `verify`, `history`, `session_id`):

```json
{ "top_k": 8, "verify": true }
```

Response gồm `expected` (đặt cạnh `result` để so trực tiếp) + `result`:

```json
{
  "testcase_id": "T01",
  "description": "Phạt xe máy không nhường đường (Điều 6, Khoản 4)",
  "tags": ["penalty", "xe-may"],
  "request_payload": { "question": "...", "top_k": 8, "verify": false },
  "expected": { "...": "..." },
  "result": {
    "B5_contract": {
      "request_intent": "penalty_lookup",
      "retrieval_policy": {
        "intensity": "default",
        "expansion": "siblings",
        "max_evidence_hint": 10,
        "filters": { "require_active": true, "document_type": "Nghị định" },
        "missing_facts": [],
        "source_intent": "penalty_lookup"
      },
      "evidence_count": 5,
      "citation_count": 5,
      "hierarchy_docs": 1,
      "formatted_context_chars": 23807,
      "expansion_executed": { "kind_counts": { "anchor": 5 }, "dropped_inactive": 0 }
    },
    "B2_echo": {
      "cleaned_query": "Phạt bao nhiêu khi đi xe máy không nhường đường cho người đi bộ",
      "legal_domain": "xử phạt vi phạm giao thông",
      "key_legal_terms": ["xe máy", "không nhường đường", "người đi bộ", "phạt", "vi phạm giao thông"],
      "intent": "penalty_lookup",
      "missing_facts": []
    },
    "sources": [
      {
        "citation": "Nghị định 168/2024/NĐ-CP - Điều 5, Khoản 6",
        "score": 0.6176,
        "law_document_number": "168/2024/NĐ-CP",
        "law_document_type": "Nghị định",
        "chapter": "Chương I",
        "article": "Tước quyền sử dụng giấy phép, chứng chỉ hành nghề có thời hạn",
        "clause": "6",
        "has_amendments": false
      }
    ],
    "answer_short": "Việc không nhường đường cho người đi bộ trên xe máy..."
  }
}
```

### 3) `POST /test_all_cases`

Body **optional**:

```json
{
  "cases": ["T01", "T24"],
  "verbose": true,
  "answer_chars": 500
}
```

- `cases` — danh sách id cần chạy (bỏ trống = chạy cả 25).
- `verbose` — `true` = kèm `sources`, `false` = chỉ contract + answer.
- `answer_chars` — độ dài `answer_short`.

Response:

```json
{
  "rag_service_url": "http://localhost:8003",
  "total": 25,
  "ok_count": 25,
  "error_count": 0,
  "results": [
    {
      "testcase_id": "T01",
      "description": "...",
      "tags": ["penalty", "xe-may"],
      "status": "ok",
      "elapsed_ms": 2031,
      "request_payload": { "...": "..." },
      "expected": { "...": "..." },
      "result": { "B5_contract": {...}, "B2_echo": {...}, "answer_short": "..." }
    }
  ]
}
```

> Case lỗi sẽ có `"status": "error"` + `"error": "..."` thay vì `result`.

### 4) `POST /question` — câu hỏi tuỳ ý

Body (**bắt buộc** có `question`):

```json
{
  "question": "Câu hỏi của tôi",
  "top_k": 5,
  "verify": false,
  "history": []
}
```

Response: `{ "request_payload": {...}, "result": { ... } }` (cùng shape `result` với `/test/{id}`).

---

## 5 contract B5 cần verify

| # | Field | Nguồn trong output | Ý nghĩa |
|---|---|---|---|
| 1 | `request_intent` | `result.B5_contract.request_intent` | B2 phân loại intent (penalty / rule / procedure / list_*) |
| 2 | `retrieval_policy` | `result.B5_contract.retrieval_policy` | intensity + expansion + filters (B2 quyết định) |
| 3 | `evidence_count` | `result.B5_contract.evidence_count` | Số evidence B5 build được từ B4 |
| 4 | `hierarchy` | `result.B5_contract.hierarchy_docs` + `expansion_executed` | Có expansion không, kind nào |
| 5 | `formatted_context_chars` | `result.B5_contract.formatted_context_chars` | Độ dài context B5 format cho B6 |

## Phân bố 25 testcase

| Intent | Số case | Testcase ID |
|---|---|---|
| penalty_lookup | 10 | T01-T10 |
| rule_lookup | 4 | T11-T14 |
| procedure_lookup | 3 | T15-T17 |
| list_chapters / list_articles / list_clauses | 4 | T18-T21 |
| follow-up (có history) | 2 | T22, T23 |
| missing-fact | 2 | T24, T25 |

## Lưu ý quan trọng

- **`verify: false`**: tắt B7 (verification) để response gọn, output chỉ chứa B1-B5 contract.
- **`top_k: 5`**: mặc định theo PLAN_B2_B4. Có thể override qua body.
- **History**: follow-up case (T22, T23) tự động gửi kèm history trong `input_payload`.
- **Harness chạy ở port 8099** riêng, không xung đột với rag-service (8003) hay các service khác.
- **Đổi testcase**: sửa trực tiếp file `expected_contracts/Txx.json` rồi restart harness là có hiệu lực.
- **Port**: đổi qua ENV `TEST_HARNESS_PORT`; đổi rag-service URL qua ENV `RAG_SERVICE_URL`.

## Sửa lỗi đã làm

- `app/api/routes/chat.py`: bỏ `session_id=...` khi gọi `run_pipeline` (bug hiện có, không nằm trong scope B2-B4 nhưng cần để API hoạt động).
- Folder `b2-b5-test` → đổi thành `b2_b5_test` (dấu `-` không hợp lệ với Python package).
- Gộp `api_one_by_one.py` + `test_inputs.py` + `test_pipeline_to_b5.py` → `harness.py` (1 file duy nhất, nguồn data là `expected_contracts/*.json`).
- Trước đây bỏ phần auto-test để kiểm thử thủ công bằng Postman; hiện có thêm
  bộ regression tests offline ở trên, độc lập với API harness.

---

## Phụ lục: lệnh tương đương cho PowerShell

```powershell
cd h:\Python\tro_ly_luat\backend\services\rag-service
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONPATH = "$pwd"
python -m uvicorn app.main:app --host 0.0.0.0 --port 8003
```

```powershell
cd h:\Python\tro_ly_luat\backend\services\rag-service
$env:PYTHONIOENCODING = "utf-8"
python tests\b2_b5_test\harness.py
```

> Nếu muốn log vào file (thay vì console), dùng launcher `run_local.bat` —
> nó ghi stdout/stderr vào `runtime-logs/`.

```powershell
# Gọi testcase (single-quote cho JSON, không cần escape)
curl.exe http://localhost:8099/cases
curl.exe http://localhost:8099/test/T01
curl.exe -X POST http://localhost:8099/test/T01 -H "Content-Type: application/json" -d '{"top_k": 8}'
curl.exe -X POST http://localhost:8099/test_all_cases -H "Content-Type: application/json" -d '{"verbose": true}'
curl.exe -X POST http://localhost:8099/question -H "Content-Type: application/json" -d '{"question":"Câu hỏi mới của tôi","top_k":5,"verify":false}'

# Lấy payload T01
(Invoke-RestMethod http://localhost:8099/cases).cases |
  Where-Object { $_.id -eq 'T01' } |
  Select-Object -ExpandProperty payload | ConvertTo-Json -Depth 10
```

> **Tip dùng chung:** `curl` trên Windows là `curl.exe` của `System32`.
> Nếu gõ `curl` bị báo nhầm sang PowerShell alias `Invoke-WebRequest`, dùng `curl.exe`.
>
> **Lưu ý encoding:** PowerShell 5.1 `Invoke-RestMethod` gửi body UTF-8 sai cách
> với tiếng Việt → server báo `"There was an error parsing the body"`.
> Dùng **Postman** (tự set UTF-8) hoặc `curl.exe -d` với file `.json` là ổn.
