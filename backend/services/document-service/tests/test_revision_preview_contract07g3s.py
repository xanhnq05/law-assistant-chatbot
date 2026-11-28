"""Export actual staged inventory to the offline G3S/G3W reader tests."""
from types import SimpleNamespace

from app.schemas.document import DocumentMetadata
from app.services import revision_writers
from test_ingestion07b1 import env, metadata
from test_revision_embedding07g3v import encoder_world
from test_revision_writers07g3r import world


def test_export_actual_writer_inventory(encoder_world, request, monkeypatch, env):
    s = encoder_world
    def form(number, state="partial_expired", **values):
        return DocumentMetadata.model_validate({**metadata(number).model_dump(), "status": state, **values})
    long = "Chương I\nPhần thử\nMục 1. Phạm vi\nĐiều 1. Quy tắc\n1. LONG_CLAUSE\na) EXACT_POINT\n2. OLD_ONLY\nĐiều 2. HEADING_ONLY"
    short = "Điều 1. Quy tắc\n1. SHORT_ONLY\na) NEW_POINT"
    items = {}
    mixed = "Chương I\nPhần thử\nĐiều 1. Mở đầu\n1. DIRECT_BODY\nMục 1. Phạm vi\nĐiều 2. Điều trong mục\n1. SECTION_BODY"
    for key, text, m in [("long",long,form(1)), ("short",short,form(1)), ("unknown",short,form(2,"active")),
                         ("heading","Điều 2. HEADING_ONLY",form(3)), ("mixed",mixed,form(5))]:
        row, worker = s.submit(key, text, m)
        worker.run()
        items[key] = row
    for key, pin in [("verified", items["long"]["_id"]), ("unverified", None)]:
        row, worker = s.submit(key, "Điều 1. Sửa đổi Điều 1 Nghị định số 1/2020/NĐ-CP\nNội dung sửa đổi.",
            form(4, document_type="AMENDMENT", amends_document_id=items["long"]["law_id"], amends_revision_id=pin))
        worker.run()
        items[key] = row
    assert all(r["writer_state"] == "INDEX_STAGED" for r in items.values())
    assert items["long"]["law_id"] == items["short"]["law_id"]
    s.configure("b", b"another artifact")
    row, worker = s.submit("alternate", short, form(1))
    worker.run()
    items["alternate"] = row
    with monkeypatch.context() as patch:
        patch.delenv("REVISION_EMBEDDING_SNAPSHOT")
        patch.delenv("REVISION_EMBEDDING_ARTIFACT_SHA256")
        patch.setattr(revision_writers, "HFEmbedder",
                      lambda: SimpleNamespace(embed=lambda texts: [[.125]*384 for _ in texts]))
        row, worker = s.submit("legacy", short, form(1))
        worker.run()
    # Emulate a pre-G3V receipt. Its inventory was created without fingerprint metadata.
    row.pop("embedding_binding")
    row.pop("embedding_binding_sha256")
    items["legacy"] = row
    request.node.user_properties.append(("writer_inventory", dict(records=items, rows=s.nodes["stage"],
                                        namespaces=s.indexes["stage.example"],
                                        original_hex={k: v.hex() for k, v in env.bucket.objects.items()})))
