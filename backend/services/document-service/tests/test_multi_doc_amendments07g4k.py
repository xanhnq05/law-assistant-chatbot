"""TASK07G4K: Generalized synthetic multi-document amendment resolution & reconciliation tests.

Uses strictly synthetic document numbers (e.g. 410/2031/NĐ-CP, 512/2032/NĐ-CP, 618/2033/NĐ-CP,
790/2034/NĐ-CP, 895/2035/NĐ-CP) completely distinct from corpus documents.
"""
from copy import deepcopy
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api.routes import admin
from app.schemas.document import DocumentMetadata
from app.services import revision_service as rev
from app.services.docx_parser import Paragraph
from app.services.legal_structure_parser import parse_document
from app.services.relationship_contracts import normalize_number
from app.services.scoped_amendments import (
    checksum,
    extract,
    resolve_scoped,
    summarize_pending_targets,
    temporal_order,
)
from test_ingestion07b1 import env, metadata
from test_revision_foundation07g3q import staging
from test_revision_writers07g3r import world


def make_doc(owner: str, number: str, articles: list[tuple[str, str, list[tuple[str, list[tuple[str, str]]]]]]):
    built = []
    for art_num, title, clauses in articles:
        aid = f"{owner}-A-{art_num}"
        cl_list = []
        for idx, (ctext, pts) in enumerate(clauses, 1):
            cid = f"{aid}-K{idx}"
            pt_list = [dict(id=f"{cid}-P{lbl}", document_id=owner, clause_id=cid, number=lbl, text=ptxt)
                       for lbl, ptxt in pts]
            cl_list.append(dict(id=cid, document_id=owner, article_id=aid, number=str(idx), text=ctext, points=pt_list))
        built.append(dict(
            id=aid, document_id=owner, chapter_id=f"{owner}-CH-I", section_id=None,
            number=str(art_num), title=title, text="\n".join(c["text"] for c in cl_list), clauses=cl_list,
        ))
    return dict(
        schema_version="1.1.0",
        document=dict(id=owner, number=number, status="unknown"),
        chapters=[dict(id=f"{owner}-CH-I", document_id=owner, number="I", title="CHƯƠNG I", sections=[], articles=built)],
    )


def test_one_decree_amends_three_documents_with_same_article_clause_numbers_and_missing_third():
    # Two existing targets share identical Điều 4 khoản 2 labels; third target is not yet imported.
    t1 = make_doc("D410-2031-ND-CP", "410/2031/NĐ-CP", [
        ("4", "Quy định hồ sơ kho A", [("Hồ sơ sơ bộ.", []), ("Thời hạn lưu trữ là 10 ngày làm việc.", [("a", "Bản giấy."), ("b", "Bản sao.")])]),
    ])
    t2 = make_doc("D512-2032-ND-CP", "512/2032/NĐ-CP", [
        ("4", "Quy định hồ sơ kho B", [("Hồ sơ chung.", []), ("Cơ quan cấp huyện tiếp nhận đăng ký.", [])]),
    ])
    src_lines = [
        "Điều 1. Phạm vi điều chỉnh",
        "Nghị định này quy định phân cấp quản lý chuyên ngành theo Nghị quyết số 901/2030/QH15.",
        "Điều 2. Sửa đổi, bổ sung một số điều của Nghị định số 410/2031/NĐ-CP quy định chi tiết Luật số 301/2029/QH15",
        "1. Sửa đổi, bổ sung khoản 2 Điều 4 của Nghị định đó như sau:",
        "“2. Thời hạn lưu trữ là 05 ngày làm việc theo quy định tại Nghị định số 512/2032/NĐ-CP.”.",
        "2. Sửa đổi, bổ sung các điểm tại khoản 2 Điều 4 như sau:",
        "a) Sửa đổi, bổ sung điểm a như sau:",
        "“a) Bản điện tử có ký số;”.",
        "b) Bãi bỏ điểm b.",
        "Điều 3. Sửa đổi, bổ sung một số điều của Nghị định số 512/2032/NĐ-CP (được sửa đổi, bổ sung bởi Nghị định số 550/2033/NĐ-CP)",
        "1. Thay thế cụm từ “cấp huyện” bằng cụm từ “cấp tỉnh” tại khoản 2 Điều 4.",
        "2. Bổ sung khoản 3 vào sau khoản 2 Điều 4 như sau:",
        "“3. Đăng ký trực tuyến qua cổng thông tin chuyên ngành.”.",
        "Điều 4. Sửa đổi, bổ sung một số điều của Nghị định số 618/2033/NĐ-CP",
        "1. Sửa đổi, bổ sung khoản 2 Điều 4 như sau:",
        "“2. Quy trình thẩm định mới.”.",
        "Điều 5. Hiệu lực thi hành",
        "1. Nghị định này có hiệu lực thi hành từ ngày 15 tháng 8 năm 2034.",
    ]
    src = parse_document([Paragraph(line) for line in src_lines], "D790-2034-ND-CP", "amendment", operative_points=True)
    src["document"]["number"] = "790/2034/NĐ-CP"
    record = {
        "_id": "rev-790",
        "law_id": "D790-2034-ND-CP",
        "amendment_profile": "scoped-v2",
        "metadata": {
            "document_type": "AMENDMENT",
            "amends_document_id": "D410-2031-ND-CP",
            "amends_revision_id": "rev-410",
            "target_revisions": {"D410-2031-ND-CP": "rev-410", "D512-2032-ND-CP": "rev-512"},
        },
    }
    docs = {"D410-2031-ND-CP": t1, "D512-2032-ND-CP": t2}
    hashes = {k: checksum(v) for k, v in docs.items()}
    pins = {"D410-2031-ND-CP": "rev-410", "D512-2032-ND-CP": "rev-512"}
    proofs = resolve_scoped(
        record, src, t1, hashes["D410-2031-ND-CP"], [],
        target_documents=docs, target_hashes=hashes, target_revisions=pins,
        known_target_ids={normalize_number(v["document"]["number"]): k for k, v in docs.items()},
    )
    # Cited documents 901/2030/QH15, 301/2029/QH15, 550/2033/NĐ-CP must NEVER appear as target documents!
    target_doc_ids = {p["target_endpoint"]["document_id"] for p in proofs}
    assert target_doc_ids == {"D410-2031-ND-CP", "D512-2032-ND-CP", "D618-2033-ND-CP"}

    by_src = {}
    for p in proofs:
        by_src.setdefault(p["source"], []).append(p)

    # Contextual shorthand ("Nghị định đó") + quoted mention of 512 does NOT confuse target 410!
    p_a2_k1, = by_src["D790-2034-ND-CP-A-2-K1"]
    assert p_a2_k1["status"] == "valid"
    assert p_a2_k1["target"] == "D410-2031-ND-CP-A-4-K2"
    assert p_a2_k1["target_endpoint"]["document_id"] == "D410-2031-ND-CP"

    # Nested parent scope inheritance on A2-K2-Pa and A2-K2-Pb
    p_pa, = by_src["D790-2034-ND-CP-A-2-K2-Pa"]
    p_pb, = by_src["D790-2034-ND-CP-A-2-K2-Pb"]
    assert p_pa["status"] == p_pb["status"] == "valid"
    assert p_pa["target"] == "D410-2031-ND-CP-A-4-K2-Pa"
    assert p_pb["target"] == "D410-2031-ND-CP-A-4-K2-Pb" and p_pb["kind"] == "REPEAL_UNIT"

    # Same Điều 4 khoản 2 in second target 512/2032/NĐ-CP resolves to D512, never D410!
    p_a3_k1, = by_src["D790-2034-ND-CP-A-3-K1"]
    assert p_a3_k1["status"] == "valid"
    assert p_a3_k1["target"] == "D512-2032-ND-CP-A-4-K2"
    assert p_a3_k1["after"] == "Cơ quan cấp tỉnh tiếp nhận đăng ký."

    # ADDS operation verifies anchor unit D512-2032-ND-CP-A-4-K2 and checks non-existence of K3
    p_add, = by_src["D790-2034-ND-CP-A-3-K2"]
    assert p_add["status"] == "valid" and p_add["kind"] == "ADD_UNIT" and p_add["operation"] == "ADDS"
    assert p_add["scope"] == {"article": "4", "clause": "3"}
    assert p_add["anchor_unit_id"] == "D512-2032-ND-CP-A-4-K2"
    assert p_add["after"] == "Đăng ký trực tuyến qua cổng thông tin chuyên ngành."

    # Missing third target 618/2033/NĐ-CP gets stable ID D618-2033-ND-CP and TARGET_DOCUMENT_NOT_AVAILABLE,
    # NEVER matched against Điều 4 khoản 2 of D410 or D512!
    p_missing, = by_src["D790-2034-ND-CP-A-4-K1"]
    assert p_missing["status"] == "unresolved"
    assert p_missing["codes"] == ["TARGET_DOCUMENT_NOT_AVAILABLE"]
    assert p_missing["target_endpoint"] == {"document_id": "D618-2033-ND-CP", "article_id": "4", "clause_id": "2"}
    assert p_missing["target"] is None

    pending = summarize_pending_targets(proofs)
    assert len(pending) == 1 and pending[0]["target_document_id"] == "D618-2033-ND-CP"


def test_ambiguous_scope_and_duplicate_candidates_fail_closed():
    t1 = make_doc("D410-2031-ND-CP", "410/2031/NĐ-CP", [("4", "Tiêu đề", [("Nội dung gốc.", [])])])
    # 1. Ambiguous heading naming two decrees
    amb_doc = parse_document([
        Paragraph("Điều 2. Sửa đổi, bổ sung một số điều của Nghị định số 410/2031/NĐ-CP và Nghị định số 512/2032/NĐ-CP"),
        Paragraph("1. Bãi bỏ khoản 1 Điều 4."),
    ], "D791-2034-ND-CP", "amendment", operative_points=True)
    rec = {"_id": "r1", "law_id": "D791-2034-ND-CP", "amendment_profile": "scoped-v2",
           "metadata": {"document_type": "AMENDMENT", "amends_document_id": "D410-2031-ND-CP", "amends_revision_id": "rev-410"}}
    out = resolve_scoped(rec, amb_doc, t1, checksum(t1), [], target_documents={"D410-2031-ND-CP": t1},
                         target_hashes={"D410-2031-ND-CP": checksum(t1)}, target_revisions={"D410-2031-ND-CP": "rev-410"})
    assert len(out) == 1 and out[0]["status"] == "ambiguous" and out[0]["codes"] == ["AMBIGUOUS_TARGET_DOCUMENT"]
    assert out[0]["target_endpoint"]["document_id"] is None

    # 2. Unscoped operative instruction with no heading target -> never uses amends_document_id default!
    unscoped_doc = parse_document([
        Paragraph("Điều 2. Quy định sửa đổi chung"),
        Paragraph("1. Bãi bỏ khoản 1 Điều 4."),
    ], "D792-2034-ND-CP", "amendment", operative_points=True)
    out2 = resolve_scoped(rec, unscoped_doc, t1, checksum(t1), [], target_documents={"D410-2031-ND-CP": t1},
                          target_hashes={"D410-2031-ND-CP": checksum(t1)}, target_revisions={"D410-2031-ND-CP": "rev-410"})
    assert len(out2) == 1 and out2[0]["status"] == "ambiguous" and out2[0]["codes"] == ["UNSCOPED_TARGET_DOCUMENT"]

    # 3. Duplicate address in same instruction fails closed
    with pytest.raises(ValueError, match="DUPLICATE_ADDRESS"):
        extract("Bãi bỏ khoản 1 Điều 4 và khoản 1 Điều 4.")


def test_late_target_import_reconciliation_retry_target_revision_change_and_two_amendments(world):
    s = world
    app = FastAPI()
    app.include_router(admin.router)
    app.dependency_overrides[admin.require_admin] = lambda: {"id": "tester"}

    def doc_form(num: str, year: int, kind="ORIGINAL", eff=None, **extra):
        return DocumentMetadata(
            title=f"Văn bản thử nghiệm {num}",
            document_type=kind,
            document_number=num,
            document_year=year,
            date_enacted=f"{year}-01-10",
            date_effective=eff or f"{year}-02-01",
            issuing_authority="Chính phủ",
            **extra,
        )

    t1_text = "Điều 5. Quy định kiểm định\n1. Chu kỳ kiểm định ban đầu là 24 tháng."
    t2_v1_text = "Điều 5. Quy định cấp phép\n1. Thời hạn giải quyết tại cấp huyện là 07 ngày."
    t2_v2_text = "Điều 5. Quy định cấp phép\n1. Thời hạn giải quyết tại cấp huyện là 05 ngày."

    am1_text = "\n".join([
        "Điều 2. Sửa đổi, bổ sung một số điều của Nghị định số 410/2021/NĐ-CP",
        "1. Thay thế cụm từ “24 tháng” bằng cụm từ “18 tháng” tại khoản 1 Điều 5.",
        "Điều 3. Sửa đổi, bổ sung một số điều của Nghị định số 512/2022/NĐ-CP",
        "1. Thay thế cụm từ “cấp huyện” bằng cụm từ “cấp xã” tại khoản 1 Điều 5.",
        "Điều 4. Hiệu lực thi hành",
        "1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 3 năm 2023.",
    ])
    am2_text = "\n".join([
        "Điều 2. Sửa đổi, bổ sung một số điều của Nghị định số 410/2021/NĐ-CP",
        "1. Sửa đổi, bổ sung khoản 1 Điều 5 như sau:",
        "“1. Chu kỳ kiểm định định kỳ là 12 tháng.”.",
        "Điều 3. Hiệu lực thi hành",
        "1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 6 năm 2024.",
    ])

    # Step 1: Import Target 1 (410/2021/NĐ-CP)
    r_t1, w = s.submit("t1-v1", t1_text, doc_form("410/2021/NĐ-CP", 2021))
    w.run()

    # Step 2: Import Amendment 1 BEFORE Target 2 (512/2022/NĐ-CP) exists!
    r_am1_initial, w = s.submit(
        "am1-initial",
        am1_text,
        doc_form("790/2023/NĐ-CP", 2023, "AMENDMENT", eff="2023-03-01", amends_document_id=r_t1["law_id"], amends_revision_id=r_t1["_id"]),
    )
    w.run()
    root_initial = json.loads(s.nodes["stage"][r_am1_initial["_id"] + ":" + r_am1_initial["law_id"]]["payload"])
    p_t1_init, p_t2_init = root_initial["amendment_proofs"]
    assert p_t1_init["status"] == "valid" and p_t1_init["target"] == "D410-2021-ND-CP-A-5-K1"
    assert p_t2_init["status"] == "unresolved" and p_t2_init["codes"] == ["TARGET_DOCUMENT_NOT_AVAILABLE"]
    assert p_t2_init["target_endpoint"]["document_id"] == "D512-2022-ND-CP" and p_t2_init["target"] is None

    # Step 3: Admin imports missing Target 2 (v1) later, then reconciles via HTTP API without code/DB edits!
    r_t2_v1, w = s.submit("t2-v1", t2_v1_text, doc_form("512/2022/NĐ-CP", 2022))
    w.run()

    with TestClient(app) as client:
        resp1 = client.post(
            f"/admin/documents/{r_am1_initial['law_id']}/revisions/{r_am1_initial['_id']}/reconcile",
            headers={"Idempotency-Key": "reconcile-t2-v1"},
            json={"target_revisions": {r_t2_v1["law_id"]: r_t2_v1["_id"]}},
        )
        assert resp1.status_code == 200, resp1.text
        # Idempotent retry with same Idempotency-Key returns exact same reconciled revision!
        resp1_retry = client.post(
            f"/admin/documents/{r_am1_initial['law_id']}/revisions/{r_am1_initial['_id']}/reconcile",
            headers={"Idempotency-Key": "reconcile-t2-v1"},
            json={"target_revisions": {r_t2_v1["law_id"]: r_t2_v1["_id"]}},
        )
        assert resp1_retry.status_code == 200
        assert resp1_retry.json()["revision_id"] == resp1.json()["revision_id"] != r_am1_initial["_id"]

        rec_id_v1 = resp1.json()["revision_id"]
        # Old revision remains immutable in staging!
        old_root_after = json.loads(s.nodes["stage"][r_am1_initial["_id"] + ":" + r_am1_initial["law_id"]]["payload"])
        assert old_root_after == root_initial

        root_rec_v1 = json.loads(s.nodes["stage"][rec_id_v1 + ":" + r_am1_initial["law_id"]]["payload"])
        p1_v1, p2_v1 = root_rec_v1["amendment_proofs"]
        assert p1_v1["status"] == p2_v1["status"] == "valid"
        assert p2_v1["target"] == "D512-2022-ND-CP-A-5-K1"
        assert p2_v1["after"] == "Thời hạn giải quyết tại cấp xã là 07 ngày."

        # Step 4: Target 2 changes to revision v2 -> re-reconciling produces distinct revision & invalidates old proof digest!
        r_t2_v2, w = s.submit("t2-v2", t2_v2_text, doc_form("512/2022/NĐ-CP", 2022))
        w.run()
        resp2 = client.post(
            f"/admin/documents/{r_am1_initial['law_id']}/revisions/{rec_id_v1}/reconcile",
            headers={"Idempotency-Key": "reconcile-t2-v2"},
            json={"target_revisions": {r_t2_v2["law_id"]: r_t2_v2["_id"]}},
        )
        assert resp2.status_code == 200
        rec_id_v2 = resp2.json()["revision_id"]
        assert rec_id_v2 not in {r_am1_initial["_id"], rec_id_v1}
        root_rec_v2 = json.loads(s.nodes["stage"][rec_id_v2 + ":" + r_am1_initial["law_id"]]["payload"])
        _, p2_v2 = root_rec_v2["amendment_proofs"]
        assert p2_v2["status"] == "valid"
        assert p2_v2["after"] == "Thời hạn giải quyết tại cấp xã là 05 ngày."
        assert p2_v2["target_revision"] == r_t2_v2["_id"] != p2_v1["target_revision"]
        assert checksum(p2_v2) != checksum(p2_v1)

    # Step 5: Two amendments targeting the same unit D410-2021-ND-CP-A-5-K1 preserve independent revisions & chronology
    r_am2, w = s.submit(
        "am2",
        am2_text,
        doc_form("895/2024/NĐ-CP", 2024, "AMENDMENT", eff="2024-06-01", amends_document_id=r_t1["law_id"], amends_revision_id=r_t1["_id"]),
    )
    w.run()
    root_am2 = json.loads(s.nodes["stage"][r_am2["_id"] + ":" + r_am2["law_id"]]["payload"])
    p_am2, = root_am2["amendment_proofs"]
    assert p_am2["status"] == "valid" and p_am2["target"] == p1_v1["target"] == "D410-2021-ND-CP-A-5-K1"
    order = temporal_order([p_am2, p1_v1])
    assert order["status"] == "CHRONOLOGY_ONLY"
    assert [ev[0] for ev in order["events"]] == ["2023-03-01", "2024-06-01"]
