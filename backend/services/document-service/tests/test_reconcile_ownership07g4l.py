"""TASK07G4L Section 9: Admin reconcile ownership, multi-admin isolation, auth, and idempotent retry tests."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from unittest.mock import Mock

from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
import jwt
import pytest

from app.api.routes import admin
from app.repositories import auth_guard
from test_ingestion07b1 import env  # noqa: F401
from test_original_download07g4g import SECRET
from test_revision_foundation07g3q import staging


ADMIN_A = "0000000000000000000000a1"
ADMIN_B = "0000000000000000000000b2"
REGULAR_USER = "0000000000000000000000c3"


def make_jwt(sub: str, role: str) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": sub, "role": role, "iat": now, "exp": now + timedelta(hours=1)}, SECRET, algorithm="HS256")


def make_docx_bytes(lines: list[str]) -> bytes:
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.fixture
def multi_user_client(staging, monkeypatch):
    directory = {
        ADMIN_A: {"email": "admin.a@fixture.invalid", "name": "Admin A", "role": "admin"},
        ADMIN_B: {"email": "admin.b@fixture.invalid", "name": "Admin B", "role": "admin"},
        REGULAR_USER: {"email": "user@fixture.invalid", "name": "User C", "role": "user"},
    }
    users = Mock(spec=["find_one"])

    def find_user(query, *_a, **_kw):
        raw_id = str(query.get("_id", ""))
        row = directory.get(raw_id)
        return dict(_id=query["_id"], **row) if row else None

    users.find_one.side_effect = find_user
    monkeypatch.setattr(auth_guard, "get_database", lambda: {"users": users})
    monkeypatch.setattr(auth_guard, "JWT_SECRET_KEY", SECRET)
    monkeypatch.setattr(auth_guard, "JWT_ALGORITHM", "HS256")
    api = FastAPI()
    api.include_router(admin.router)
    with TestClient(api) as test:
        yield test


def _upload_doc(client: TestClient, auth_token: str, meta: dict, lines: list[str]):
    return client.post(
        "/admin/documents/upload",
        headers={"Authorization": f"Bearer {auth_token}"},
        data={"metadata_json": json.dumps(meta)},
        files={
            "files": (
                "doc.docx",
                make_docx_bytes(lines),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )


def test_cross_admin_amendment_and_target_reconcile_enforces_strict_owner_isolation(multi_user_client, staging):
    """Admin A uploads amendment; Admin B uploads target -> strict per-user_id ownership rejects cross-admin reconcile."""
    tok_a = make_jwt(ADMIN_A, "admin")
    tok_b = make_jwt(ADMIN_B, "admin")

    # Admin A uploads amendment referencing not-yet-imported target 810/2023/NĐ-CP
    amend_meta = {
        "title": "Nghị định sửa đổi thử nghiệm 820",
        "document_type": "AMENDMENT",
        "document_number": "820/2025/NĐ-CP",
        "document_year": 2025,
        "issuing_authority": "Chính phủ",
        "date_enacted": "2025-05-01",
        "date_effective": "2025-07-01",
    }
    r_amend = _upload_doc(multi_user_client, tok_a, amend_meta, [
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 810/2023/NĐ-CP",
        "1. Sửa đổi, bổ sung khoản 1 Điều 2 của Nghị định đó như sau:",
        "“1. Thời hạn giải quyết là 05 ngày làm việc.”.",
    ])
    assert r_amend.status_code == 201
    amend_ack = r_amend.json()

    # Admin B uploads target 810/2023/NĐ-CP
    target_meta = {
        "title": "Nghị định gốc thử nghiệm 810",
        "document_type": "ORIGINAL",
        "document_number": "810/2023/NĐ-CP",
        "document_year": 2023,
        "issuing_authority": "Chính phủ",
        "date_enacted": "2023-03-01",
        "date_effective": "2023-05-01",
    }
    r_target = _upload_doc(multi_user_client, tok_b, target_meta, [
        "Điều 2. Thời hạn giải quyết",
        "1. Thời hạn giải quyết là 10 ngày làm việc.",
    ])
    assert r_target.status_code == 201
    target_ack = r_target.json()

    reconcile_url = f"/admin/documents/{amend_ack['doc_id']}/revisions/{amend_ack['revision_id']}/reconcile"

    # Case 1a: Admin A tries to reconcile using Admin B's target revision -> 409 UNVERIFIED_TARGET_REVISION
    res_a = multi_user_client.post(
        reconcile_url,
        headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": "cross-admin-a"},
        json={"target_revisions": {target_ack["doc_id"]: target_ack["revision_id"]}},
    )
    assert res_a.status_code == 409
    assert res_a.json()["detail"]["code"] == "UNVERIFIED_TARGET_REVISION"

    # Case 1b: Admin B tries to reconcile Admin A's amendment revision -> 404 Revision not found
    res_b = multi_user_client.post(
        reconcile_url,
        headers={"Authorization": f"Bearer {tok_b}", "Idempotency-Key": "cross-admin-b"},
        json={"target_revisions": {target_ack["doc_id"]: target_ack["revision_id"]}},
    )
    assert res_b.status_code == 404
    assert len(staging.collection.rows) == 2


def test_two_authenticated_admins_manage_own_reconciliations_and_retry_is_idempotent(multi_user_client, staging):
    """Both authenticated admins succeed within their own revision partitions; retries never create duplicate revisions."""
    for idx, (uid, key_prefix) in enumerate([(ADMIN_A, "adm-a"), (ADMIN_B, "adm-b")], start=1):
        tok = make_jwt(uid, "admin")
        amend_resp = _upload_doc(multi_user_client, tok, {
            "title": f"Nghị định sửa đổi {830 + idx}",
            "document_type": "AMENDMENT",
            "document_number": f"{830 + idx}/2025/NĐ-CP",
            "document_year": 2025,
            "issuing_authority": "Chính phủ",
            "date_enacted": "2025-05-01",
            "date_effective": "2025-07-01",
        }, [
            f"Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số {810 + idx}/2023/NĐ-CP",
            "1. Sửa đổi, bổ sung khoản 1 Điều 2 của Nghị định đó như sau:",
            "“1. Quy định mới.”.",
        ])
        target_resp = _upload_doc(multi_user_client, tok, {
            "title": f"Nghị định đích {810 + idx}",
            "document_type": "ORIGINAL",
            "document_number": f"{810 + idx}/2023/NĐ-CP",
            "document_year": 2023,
            "issuing_authority": "Chính phủ",
            "date_enacted": "2023-03-01",
            "date_effective": "2023-05-01",
        }, [
            "Điều 2. Quy định chung",
            "1. Quy định cũ.",
        ])
        assert amend_resp.status_code == target_resp.status_code == 201
        am, tg = amend_resp.json(), target_resp.json()
        url = f"/admin/documents/{am['doc_id']}/revisions/{am['revision_id']}/reconcile"
        before_count = len(staging.collection.rows)

        # First reconcile + idempotent retry with same Idempotency-Key + content retry without Idempotency-Key
        first = multi_user_client.post(
            url,
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": f"{key_prefix}-reconcile-1"},
            json={"target_revisions": {tg["doc_id"]: tg["revision_id"]}},
        )
        retry_same_key = multi_user_client.post(
            url,
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": f"{key_prefix}-reconcile-1"},
            json={"target_revisions": {tg["doc_id"]: tg["revision_id"]}},
        )
        assert first.status_code == retry_same_key.status_code == 200
        assert first.json()["revision_id"] == retry_same_key.json()["revision_id"]
        assert first.json()["revision_id"] != am["revision_id"]
        assert len(staging.collection.rows) == before_count + 1

        # Content-based retry without explicit Idempotency-Key is also deterministic per (owner, metadata, bytes)
        c1 = multi_user_client.post(
            url,
            headers={"Authorization": f"Bearer {tok}"},
            json={"target_revisions": {tg["doc_id"]: tg["revision_id"]}},
        )
        c2 = multi_user_client.post(
            url,
            headers={"Authorization": f"Bearer {tok}"},
            json={"target_revisions": {tg["doc_id"]: tg["revision_id"]}},
        )
        assert c1.status_code == c2.status_code == 200
        assert c1.json()["revision_id"] == c2.json()["revision_id"]


@pytest.mark.parametrize(("auth_header", "expected_status"), [
    (None, 401),
    ("Bearer invalid-token", 401),
    (f"Bearer {make_jwt(REGULAR_USER, 'user')}", 403),
])
def test_reconcile_rejects_unauthenticated_and_non_admin_user_with_zero_mutations(
    multi_user_client, staging, auth_header, expected_status
):
    headers = {"Authorization": auth_header} if auth_header else {}
    resp = multi_user_client.post(
        "/admin/documents/D820-2025-ND-CP/revisions/00000000-0000-0000-0000-000000000001/reconcile",
        headers=headers,
        json={"target_revisions": {"D810-2023-ND-CP": "00000000-0000-0000-0000-000000000002"}},
    )
    assert resp.status_code == expected_status
    assert not staging.collection.rows
