"""Source-backed compound heading and document-target inheritance."""
import pytest
from tests.test_amendment_relationships import TARGET, NUMBER, amendment, contracts, detect, law
from app.services.relationship_contracts import build_relationship_contracts

@pytest.mark.parametrize("title,heading,body,valid", [
    ("Sửa đổi, bổ sung một số điều của Nghị định số "+NUMBER, "Sửa đổi, bổ sung khoản 1 Điều 3", "“1. Văn bản thử nghiệm.”.", True),
    ("Sửa đổi, bổ sung một số điều của Nghị định số "+NUMBER, "Sửa đổi, bổ sung khoản 1 Điều 3", "“2. Khác khoản.”.", False),
    ("Tham khảo Nghị định số "+NUMBER, "Sửa đổi, bổ sung khoản 1 Điều 3", "“1. Văn bản thử nghiệm.”.", False),
    ("Sửa đổi, bổ sung một số điều của Nghị định số 9/2021/NĐ-CP", "Sửa đổi, bổ sung khoản 1 Điều 3", "“1. Văn bản thử nghiệm.”.", False),
    ("Sửa đổi, bổ sung một số điều của Nghị định số "+NUMBER, "Sửa đổi, bổ sung khoản 1, khoản 2 Điều 3", "“1. Văn bản thử nghiệm.”.", False),
])
def test_inherit_only_single_named_existing_clause(title,heading,body,valid):
    doc=amendment(heading)
    doc["document"]["title"]=title
    doc["chapters"][0]["articles"][0]["text"]=body
    result = build_relationship_contracts(detect(doc), source_document=doc, target_documents={TARGET: law()},
                                          metadata_target_id=TARGET, source_title_evidence=title)
    assert bool(result["canonical"])==valid
    if valid:
        item=result["items"][0]
        assert item["target_ref"]==TARGET+"-A-3-K1"
        assert result["canonical"][0]["relationships"][0]["type"]=="AMENDS"
        assert item["source_basis"]["quoted_text"]==body
        assert item["source_basis"]["instruction"]==heading

def test_title_from_form_alone_cannot_supply_target():
    doc = amendment("Sửa đổi, bổ sung khoản 1 Điều 3")
    doc["document"]["title"] = "Sửa đổi, bổ sung một số điều của Nghị định số " + NUMBER
    doc["chapters"][0]["articles"][0]["text"] = "“1. Văn bản thử nghiệm.”."
    assert not contracts(detect(doc), doc)["canonical"]
