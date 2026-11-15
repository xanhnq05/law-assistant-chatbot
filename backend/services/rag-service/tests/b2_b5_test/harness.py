r"""B2-B5 Test Harness — file DUY NHẤT (gom data + server) để test bằng Postman.

Vai trò:
  - Load 25 testcase từ `expected_contracts/T*.json` (nguồn dữ liệu duy nhất).
  - Expose HTTP server (mặc định port 8099) để bạn gọi bằng Postman / curl.
  - Forward sang `POST /api/chat` của rag-service (port 8003) và rút gọn output
    thành contract B5 + B2 echo + sources + answer ngắn để dễ so với expected.

CÁCH CHẠY (Windows CMD):
    :: Terminal 1 — rag-service (port 8003)
    cd /d h:\Python\tro_ly_luat\backend
    chcp 65001
    set PYTHONIOENCODING=utf-8
    set PYTHONPATH=%CD%;%CD%\services\rag-service
    python -m uvicorn app.main:app --host 0.0.0.0 --port 8003

    :: Terminal 2 — harness này (port 8099)
    cd /d h:\Python\tro_ly_luat\backend
    set PYTHONIOENCODING=utf-8
    python services\rag-service\tests\b2_b5_test\harness.py

ENDPOINTS (Postman):
    GET  http://localhost:8099/                     → health + index
    GET  http://localhost:8099/cases                → danh sách 25 testcase (id, tags, payload, expected)
    GET  http://localhost:8099/expected/T01         → expected contract của 1 case
    GET  http://localhost:8099/test/T01             → chạy 1 case với payload mặc định
    POST http://localhost:8099/test/T01             → chạy 1 case, body = override payload
    POST http://localhost:8099/test_all_cases       → chạy lần lượt 25 case
    POST http://localhost:8099/question             → chạy câu hỏi tuỳ ý

Body cho POST /test/T01 (override, tất cả optional):
    { "top_k": 8, "verify": true, "history": [{"role":"user","content":"..."}] }

Body cho POST /test_all_cases (optional):
    { "cases": ["T01", "T02"], "verbose": true, "answer_chars": 500 }

Body cho POST /question (bắt buộc có "question"):
    { "question": "Câu hỏi của tôi", "top_k": 5, "verify": false, "history": [] }
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException

# ============================================================
# CONFIG
# ============================================================
TEST_PORT = int(os.getenv("TEST_HARNESS_PORT", "8099"))
RAG_URL = os.getenv("RAG_SERVICE_URL", "http://localhost:8003").rstrip("/")
RAG_CHAT_ENDPOINT = f"{RAG_URL}/api/chat"

CASES_DIR = Path(__file__).resolve().parent / "expected_contracts"

# Field được phép gửi sang rag-service (khớp với ChatRequest trong app/core/models.py)
ALLOWED_PAYLOAD_KEYS = ("question", "top_k", "verify", "history", "session_id")

DEFAULT_ANSWER_CHARS = 500
RAG_TIMEOUT = 120.0


# ============================================================
# LOAD TESTCASES (nguồn dữ liệu duy nhất: expected_contracts/*.json)
# ============================================================
def load_cases() -> dict[str, dict[str, Any]]:
    """Load tất cả expected_contracts/T*.json → {testcase_id: data}."""
    if not CASES_DIR.is_dir():
        raise RuntimeError(f"Không tìm thấy thư mục testcase: {CASES_DIR}")

    cases: dict[str, dict[str, Any]] = {}
    for path in sorted(CASES_DIR.glob("T*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        case_id = data.get("testcase_id") or path.stem
        data["testcase_id"] = case_id
        data["_file"] = path.name
        cases[case_id] = data
    return cases


CASES: dict[str, dict[str, Any]] = load_cases()


# ============================================================
# HELPERS
# ============================================================
def build_payload(case: dict[str, Any], override: dict[str, Any] | None = None) -> dict[str, Any]:
    """Payload gửi sang rag-service: lấy từ input_payload của case + override."""
    payload: dict[str, Any] = dict(case.get("input_payload") or {})
    payload.setdefault("question", case.get("description", ""))
    payload.setdefault("top_k", 5)
    payload.setdefault("verify", False)

    # --- Test isolation: mỗi case là 1 session độc lập ---
    # Nếu không set session_id, rag-service dùng session "default" và Memory
    # Manager gom MỌI câu hỏi của 25 case vào 1 lịch sử chung. B2 resolve
    # follow-up rồi đọc lịch sử đó → câu hỏi của case sau bị "dính" ngữ cảnh
    # của case trước (vd T10 bị ghép thêm "Chạy quá tốc độ ở khu vực đông
    # dân cư" từ T03) → cleaned_query sai, intent/missing_facts sai.
    # ⇒ Mỗi case dùng session_id riêng để chắc chắn độc lập.
    payload.setdefault("session_id", f"test-{case.get('testcase_id', 'case')}")

    if override:
        for key, value in override.items():
            if key in ALLOWED_PAYLOAD_KEYS and value is not None:
                payload[key] = value

    # Chỉ giữ field hợp lệ
    return {k: v for k, v in payload.items() if k in ALLOWED_PAYLOAD_KEYS}


def call_rag_service(payload: dict[str, Any], timeout: float = RAG_TIMEOUT) -> dict[str, Any]:
    """POST /api/chat của rag-service → JSON response."""
    with httpx.Client(timeout=timeout) as client:
        response = client.post(RAG_CHAT_ENDPOINT, json=payload)
        response.raise_for_status()
        return response.json()


def extract_contract(
    rag_response: dict[str, Any],
    *,
    answer_chars: int = DEFAULT_ANSWER_CHARS,
    include_sources: bool = True,
) -> dict[str, Any]:
    """Rút gọn response của rag-service thành contract B5 + B2 echo + sources + answer.

    Response gốc ~50KB (context_block rất dài) → chỉ giữ field quan trọng để
    đối chiếu với `expected_contracts/T*.json` bằng mắt trong Postman.
    """
    debug = rag_response.get("debug", {}) or {}
    legal_context = debug.get("legal_context", {}) or {}
    stats = legal_context.get("stats", {}) or {}
    policy = stats.get("retrieval_policy", {}) or {}

    answer = rag_response.get("answer", "") or ""
    answer_short = answer[:answer_chars] + ("..." if len(answer) > answer_chars else "")

    result: dict[str, Any] = {
        # === B5 contract: 5 field chính ===
        "B5_contract": {
            "request_intent": debug.get("intent", ""),
            "retrieval_policy": policy,
            "evidence_count": legal_context.get("evidence_count", 0),
            "citation_count": legal_context.get("citation_count", 0),
            "hierarchy_docs": legal_context.get("hierarchy_docs", 0),
            "formatted_context_chars": debug.get("context_chars", 0),
            "expansion_executed": stats.get("expansion_executed", {}),
        },
        # === B2 echo ===
        "B2_echo": {
            "cleaned_query": debug.get("cleaned_query", ""),
            "legal_domain": debug.get("legal_domain", ""),
            "key_legal_terms": debug.get("key_legal_terms", []),
            "intent": debug.get("intent", ""),
            "missing_facts": policy.get("missing_facts", []),
        },
        # === Answer (rút gọn) ===
        "answer_short": answer_short,
    }

    if include_sources:
        result["sources"] = [
            {
                "citation": s.get("citation", ""),
                "score": s.get("score", 0.0),
                "law_document_number": s.get("law_document_number", ""),
                "law_document_type": s.get("law_document_type", ""),
                "chapter": s.get("chapter_title", ""),
                "article": s.get("article_title", ""),
                "clause": s.get("clause_number", ""),
                "has_amendments": bool(s.get("related_amendments")),
            }
            for s in (rag_response.get("sources") or [])
        ]

    return result


def get_case(case_id: str) -> dict[str, Any]:
    case = CASES.get(case_id.upper())
    if case is None:
        raise HTTPException(
            status_code=404,
            detail=f"Testcase {case_id!r} không tồn tại. Xem GET /cases để biết danh sách.",
        )
    return case


# ============================================================
# FASTAPI APP
# ============================================================
app = FastAPI(
    title="B2-B5 Test Harness",
    version="2.0.0",
    description=(
        "Harness test B2→B5 qua API thật. Mỗi endpoint forward sang "
        "POST /api/chat của rag-service và trả về contract gọn để đối chiếu "
        "với expected_contracts/T*.json."
    ),
)


# ------------------------------------------------------------
# GET / — health + index
# ------------------------------------------------------------
@app.get("/")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "rag_service_url": RAG_URL,
        "rag_chat_endpoint": RAG_CHAT_ENDPOINT,
        "test_harness_port": TEST_PORT,
        "testcase_count": len(CASES),
        "endpoints": {
            "GET /cases": "Danh sách 25 testcase (id, description, tags, payload, expected)",
            "GET /expected/{case_id}": "Expected contract của 1 testcase",
            "GET /test/{case_id}": "Chạy 1 testcase với payload mặc định",
            "POST /test/{case_id}": "Chạy 1 testcase + override body (top_k/verify/history)",
            "POST /test_all_cases": "Chạy lần lượt toàn bộ testcase",
            "POST /question": "Chạy câu hỏi tuỳ ý",
        },
    }


# ------------------------------------------------------------
# GET /cases — danh sách testcase
# ------------------------------------------------------------
@app.get("/cases")
def list_cases() -> dict[str, Any]:
    return {
        "rag_url": RAG_URL,
        "count": len(CASES),
        "cases": [
            {
                "id": case["testcase_id"],
                "description": case.get("description", ""),
                "tags": case.get("tags", []),
                "has_history": bool((case.get("input_payload") or {}).get("history")),
                "payload": build_payload(case),
                "expected_contract_file": f"expected_contracts/{case.get('_file', case['testcase_id'] + '.json')}",
                "expected": case.get("expected", {}),
            }
            for case in CASES.values()
        ],
    }


# ------------------------------------------------------------
# GET /expected/{case_id} — expected contract
# ------------------------------------------------------------
@app.get("/expected/{case_id}")
def get_expected(case_id: str) -> dict[str, Any]:
    case = get_case(case_id)
    return {
        "testcase_id": case["testcase_id"],
        "description": case.get("description", ""),
        "tags": case.get("tags", []),
        "input_payload": case.get("input_payload", {}),
        "expected": case.get("expected", {}),
    }


# ------------------------------------------------------------
# POST /test/{case_id} — chạy 1 testcase
# ------------------------------------------------------------
@app.get("/test/{case_id}")
def run_case_get(case_id: str):
    """GET /test/T01 → chạy testcase T01 với payload mặc định."""
    return _run_case(case_id, override=None)


@app.post("/test/{case_id}")
def run_case(case_id: str, override: dict[str, Any] | None = None):
    """POST /test/T01 → body là override (top_k, verify, history)."""
    return _run_case(case_id, override=override)


def _run_case(case_id: str, override: dict[str, Any] | None = None) -> dict[str, Any]:
    case = get_case(case_id)
    payload = build_payload(case, override)

    answer_chars = int((override or {}).get("answer_chars", DEFAULT_ANSWER_CHARS))

    try:
        rag_response = call_rag_service(payload)
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=f"rag-service trả {exc.response.status_code}: {exc.response.text[:500]}",
        )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Không kết nối được rag-service tại {RAG_URL}: {exc}",
        )

    return {
        "testcase_id": case["testcase_id"],
        "description": case.get("description", ""),
        "tags": case.get("tags", []),
        "request_payload": payload,
        # Expected đặt cạnh result để đối chiếu trực tiếp trong Postman
        "expected": case.get("expected", {}),
        "result": extract_contract(rag_response, answer_chars=answer_chars),
    }


# ------------------------------------------------------------
# POST /test_all_cases — chạy lần lượt toàn bộ testcase
# ------------------------------------------------------------
@app.post("/test_all_cases")
def test_all_cases(body: dict[str, Any] | None = None):
    """Chạy tuần tự các testcase, trả về kết quả từng case.

    Body (optional):
        { "cases": ["T01", "T24"], "verbose": true, "answer_chars": 500 }
    """
    body = body or {}
    selected = body.get("cases") or list(CASES.keys())
    verbose = bool(body.get("verbose", False))
    answer_chars = int(body.get("answer_chars", DEFAULT_ANSWER_CHARS))

    results: list[dict[str, Any]] = []
    ok_count = 0
    error_count = 0

    for case_id in selected:
        cid = str(case_id).upper()
        case = CASES.get(cid)
        if case is None:
            error_count += 1
            results.append({
                "testcase_id": cid,
                "status": "error",
                "error": "Testcase không tồn tại",
            })
            continue

        payload = build_payload(case)
        started = time.perf_counter()
        try:
            rag_response = call_rag_service(payload)
            contract = extract_contract(rag_response, answer_chars=answer_chars)
            status = "ok"
            error = None
            ok_count += 1
        except httpx.HTTPStatusError as exc:
            contract = None
            status = "error"
            error = f"HTTP {exc.response.status_code}: {exc.response.text[:300]}"
            error_count += 1
        except httpx.RequestError as exc:
            contract = None
            status = "error"
            error = f"Không kết nối được rag-service tại {RAG_URL}: {exc}"
            error_count += 1
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        item: dict[str, Any] = {
            "testcase_id": cid,
            "description": case.get("description", ""),
            "tags": case.get("tags", []),
            "status": status,
            "elapsed_ms": elapsed_ms,
            "request_payload": payload,
            "expected": case.get("expected", {}),
        }
        if error:
            item["error"] = error
        if contract is not None:
            # Luôn kèm "sources" — evaluate.py đọc `result.sources` để kiểm tra
            # `must_contain_citation`. Trước đây chỉ trả sources khi verbose=True
            # ⇒ mọi check citation đều rỗng (vacuous pass) dù thực tế sai.
            item["result"] = contract if verbose else {
                "B5_contract": contract["B5_contract"],
                "B2_echo": contract["B2_echo"],
                "sources": contract.get("sources", []),
                "answer_short": contract["answer_short"],
            }
        results.append(item)

    return {
        "rag_service_url": RAG_URL,
        "total": len(selected),
        "ok_count": ok_count,
        "error_count": error_count,
        "results": results,
    }


# ------------------------------------------------------------
# POST /question — câu hỏi tuỳ ý
# ------------------------------------------------------------
@app.post("/question")
def ask_question(payload: dict[str, Any]):
    """POST /question với body tuỳ ý → gọi thẳng rag-service.

    Body: { "question": "...", "top_k": 5, "verify": false, "history": [] }
    """
    if "question" not in payload or not str(payload.get("question") or "").strip():
        raise HTTPException(status_code=400, detail="Thiếu 'question' trong body")

    body = dict(payload)
    body.setdefault("top_k", 5)
    body.setdefault("verify", False)
    answer_chars = int(body.pop("answer_chars", DEFAULT_ANSWER_CHARS))
    body = {k: v for k, v in body.items() if k in ALLOWED_PAYLOAD_KEYS}

    try:
        rag_response = call_rag_service(body)
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=f"rag-service trả {exc.response.status_code}: {exc.response.text[:500]}",
        )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Không kết nối được rag-service tại {RAG_URL}: {exc}",
        )

    return {
        "request_payload": body,
        "result": extract_contract(rag_response, answer_chars=answer_chars),
    }


# ============================================================
# RUN SERVER
# ============================================================
if __name__ == "__main__":
    print("=" * 70)
    print("B2-B5 Test Harness")
    print("=" * 70)
    print(f"  rag-service URL : {RAG_URL}")
    print(f"  rag endpoint    : {RAG_CHAT_ENDPOINT}")
    print(f"  test port       : {TEST_PORT}")
    print(f"  testcases       : {len(CASES)}")
    print(f"  cases source    : {CASES_DIR}")
    print()
    print("  Endpoints (Postman):")
    print(f"    GET  http://localhost:{TEST_PORT}/cases")
    print(f"    GET  http://localhost:{TEST_PORT}/expected/T01")
    print(f"    POST http://localhost:{TEST_PORT}/test/T01")
    print(f"    POST http://localhost:{TEST_PORT}/test_all_cases")
    print(f"    POST http://localhost:{TEST_PORT}/question")
    print("=" * 70)
    uvicorn.run(app, host="0.0.0.0", port=TEST_PORT, log_level="info")
