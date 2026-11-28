"""TASK03 regressions. SYNTHETIC markers are not legal content."""
import copy
from unittest.mock import Mock
import pytest
from app.services.neo4j_import_service import Neo4jImportService, REL_BACKWARD
from app.services import document_processing_service as processing
from app.schemas.document import DocumentMetadata
from test_amendment_relationships import law, amendment, detect, contracts, SOURCE, TARGET
from test_parser_integrity import complete
from fake_graph03 import Graph
from document_replay_fixtures import load_replays

def schema_law(doc_id=TARGET):
    doc = complete(law(doc_id))
    doc["schema_version"] = "1.1.0"
    doc["document"]["source_file"] = "synthetic.docx"
    return doc

def service():
    graph = Graph()
    return Neo4jImportService(driver=graph), graph

def payload(src, tgt, op="AMENDS", target=TARGET):
    return {"source_document": SOURCE, "target_document": target,
        "relationships": [{"source_ref": src, "target_ref": tgt, "type": op, "description": "SYNTHETIC"}]}

def seed(graph, id, label, owner):
    graph.nodes[id] = {"id": id, "label": label, "document_id": owner}

@pytest.mark.parametrize("src,tgt,sl,tl", [
    ("A3a", "A3a", "Article", "Article"), ("A3", "A3.K1", "Article", "Clause"),
    ("A3.K1", "A3a.K1", "Clause", "Clause"), ("A3a.K1.Pđ", "A3a.K1.Pđ", "Point", "Point")])
@pytest.mark.parametrize("operation", list(REL_BACKWARD))
@pytest.mark.parametrize("full", [True, False])
def test_endpoint_levels_unicode_operations_and_idempotency(src, tgt, sl, tl, operation, full):
    svc, graph = service()
    def full_id(doc, ref):
        parts = ref.split(".")
        return doc + "-A-" + parts[0][1:] + "".join("-" + p for p in parts[1:])
    sid, tid = full_id(SOURCE, src), full_id(TARGET, tgt)
    seed(graph, sid, sl, SOURCE); seed(graph, tid, tl, TARGET)
    data = payload(sid if full else src, tid if full else tgt, operation)
    assert svc.import_relationships(data) == 1
    assert graph.edges == {(sid, operation, tid), (tid, REL_BACKWARD[operation], sid)}
    assert svc.import_relationships(data) == 1
    assert len(graph.nodes) == 2 and len(graph.edges) == 2

@pytest.mark.parametrize("side", ["source", "target"])
def test_missing_endpoints_pending_then_retry(side):
    svc, graph = service()
    sid, tid = SOURCE + "-A-3", TARGET + "-A-3"
    seed(graph, sid if side == "target" else tid, "Article", SOURCE if side == "target" else TARGET)
    data = payload(sid, tid)
    r = svc.import_relationships_detailed(data)
    assert len(r["pending"]) == 1 and r["imported"] == [] and not graph.edges
    assert r["pending"][0]["code"] == side.upper() + "_NODE_MISSING"
    seed(graph, sid if side == "source" else tid, "Article", SOURCE if side == "source" else TARGET)
    r = svc.import_relationships_detailed(data)
    assert len(r["imported"]) == 1 and not r["pending"] and len(graph.edges) == 2

@pytest.mark.parametrize("side", ["source", "target"])
@pytest.mark.parametrize("wrong", ["label", "owner"])
def test_wrong_source_label_or_owner_is_invalid(side, wrong):
    svc, graph = service()
    seed(graph, SOURCE + "-A-3", "Article", SOURCE); seed(graph, TARGET + "-A-3", "Article", TARGET)
    node = graph.nodes[(SOURCE if side == "source" else TARGET) + "-A-3"]
    node["label" if wrong == "label" else "document_id"] = "Clause" if wrong == "label" else "OTHER"
    r = svc.import_relationships_detailed(payload(SOURCE + "-A-3", TARGET + "-A-3"))
    assert len(r["invalid"]) == 1 and not graph.edges

def test_legacy_integer_api_rejects_graph_wrong_labels_instead_of_creating_edge():
    svc, graph = service()
    seed(graph, SOURCE + "-A-3", "Clause", SOURCE)
    seed(graph, TARGET + "-A-3", "Article", TARGET)
    assert svc.import_relationships(payload("A3", "A3")) == 0
    assert not graph.edges

def test_legacy_integer_api_rejects_wrong_document_owner():
    svc, graph = service()
    seed(graph, SOURCE + "-A-3", "Article", "UNRELATED")
    seed(graph, TARGET + "-A-3", "Article", TARGET)
    assert svc.import_relationships(payload("A3", "A3")) == 0
    assert not graph.edges

def task02_artifact_replay():
    output = []
    for name, scenario in load_replays()["graph_scenarios"].items():
        svc, graph = service()
        source = scenario["input_law"]
        svc.import_document(source)
        for canonical in scenario["canonical"]:
            target = law(canonical["target_document"])
            svc.import_document(target)
            try:
                count = svc.import_relationships(canonical)
                output.append({"scenario": name, "canonical": canonical, "expected_imported": len(canonical["relationships"]),
                    "actual_imported": count, "edges": sorted(e for e in graph.edges if e[1] in set(REL_BACKWARD) | set(REL_BACKWARD.values()))})
            except Exception as exc:
                output.append({"scenario": name, "error": str(exc), "canonical": canonical})
    return output

def test_task02_saved_canonical_artifact_imports_all_seven_verified_edges():
    replay = task02_artifact_replay()
    assert sum(row.get("actual_imported", 0) for row in replay) == 7
    assert all(row["actual_imported"] == row["expected_imported"] for row in replay)

def test_batch_valid_invalid_duplicate_and_unsupported_are_accounted():
    svc, graph = service()
    seed(graph, SOURCE + "-A-3", "Article", SOURCE); seed(graph, TARGET + "-A-3", "Article", TARGET)
    data = payload(SOURCE + "-A-3", TARGET + "-A-3")
    edge = data["relationships"][0]
    data["relationships"] += [copy.deepcopy(edge), {**edge, "type": "INJECTED`"}, {**edge, "target_ref": "UNKNOWN"}]
    r = svc.import_relationships_detailed(data)
    assert [len(r[k]) for k in ("imported", "invalid", "skipped", "pending", "failed")] == [1, 2, 1, 0, 0]
    assert len(graph.edges) == 2

def test_pair_failure_does_not_leave_one_direction():
    svc, graph = service()
    seed(graph, SOURCE + "-A-3", "Article", SOURCE); seed(graph, TARGET + "-A-3", "Article", TARGET)
    graph.fail_pair = True
    r = svc.import_relationships_detailed(payload(SOURCE + "-A-3", TARGET + "-A-3"))
    assert len(r["failed"]) == 1 and not r["imported"] and not graph.edges

def test_opaque_unicode_canonical_ids_use_json_catalog_labels():
    svc, graph = service()
    source, target = law(SOURCE), law()
    sa, ta = source["chapters"][0]["articles"][0], target["chapters"][0]["articles"][0]
    sa["clauses"][0]["points"][0]["id"] = SOURCE + "-nút-đ"
    ta["clauses"][0]["points"][0]["id"] = TARGET + "-đích-đ"
    sid, tid = sa["clauses"][0]["points"][0]["id"], ta["clauses"][0]["points"][0]["id"]
    seed(graph, sid, "Point", SOURCE); seed(graph, tid, "Point", TARGET)
    r = svc.import_relationships_detailed(payload(sid, tid), source_document=source, target_document=target)
    assert len(r["imported"]) == 1 and (sid, "AMENDS", tid) in graph.edges

def test_nodes_verified_and_transaction_rolls_back_when_structural_link_missing():
    svc, graph = service()
    graph.drop_link = True
    with pytest.raises(ValueError, match="GRAPH_VERIFICATION"):
        svc.import_document(law())
    assert not graph.nodes and not graph.edges

def test_nodes_count_actual_hierarchy_text_ids_and_idempotency():
    svc, graph = service()
    expected = {"document": 1, "chapters": 1, "articles": 3, "clauses": 3, "points": 3}
    assert svc.import_document(law()) == expected
    assert svc.import_document(law()) == expected
    assert len(graph.nodes) == 11 and len(graph.edges) == 10
    assert graph.nodes[TARGET + "-A-3a-K1-Pđ"]["text"] == "SYNTHETIC"

def test_node_failure_rolls_back_document_too():
    svc, graph = service()
    original = svc._tx_upsert_hierarchy
    def fail(tx, chapters):
        original(tx, chapters)
        raise RuntimeError("SYNTHETIC_AFTER_DOCUMENT")
    svc._tx_upsert_hierarchy = fail
    with pytest.raises(RuntimeError):
        svc.import_document(law())
    assert not graph.nodes

@pytest.fixture
def pipeline03(monkeypatch):
    def run(*, nodes=None, edges=None, vectors=None, target=None, configured=None, supplied=None, repo_error=None, storage_error=None):
        doc = amendment()
        repo, files, coll, logs = Mock(), Mock(), Mock(), Mock()
        repo.load_law.side_effect = repo_error
        repo.load_law.return_value = schema_law() if target is None else target
        repo.save_law.return_value = ""
        repo.merge_relationships_for_law.side_effect = storage_error
        files.list_originals.return_value = ["synthetic.docx"]
        files.download.return_value = b"SYNTHETIC"
        events = []
        monkeypatch.setattr(processing, "parse_document", lambda **kw: copy.deepcopy(doc))
        monkeypatch.setattr(processing, "extract_paragraphs_from_files", lambda data: [])
        monkeypatch.setattr(processing, "get_documents_collection", lambda: coll)
        monkeypatch.setattr(processing, "_log_processing", logs)
        def node_import(*args, **kw):
            events.append("nodes")
            return nodes if nodes is not None else {"enabled": True, "imported": True}
        def edge_import(data, *args, **kw):
            events.append("edges")
            assert data["relationships"][0]["target_ref"] == TARGET + "-A-3"
            return edges if edges is not None else {"enabled": True, "imported": True, "edges": 1,
                "report": {"imported": data["relationships"], "pending": [], "invalid": [], "failed": [], "skipped": []}}
        edge_mock = Mock(side_effect=edge_import)
        monkeypatch.setattr(processing, "_import_neo4j_safe", node_import)
        monkeypatch.setattr(processing, "_import_neo4j_relationships_safe", edge_mock)
        monkeypatch.setattr(processing, "_import_pinecone_safe", lambda *a: vectors if vectors is not None else {"enabled": True, "imported": True, "vectors": 1})
        meta = DocumentMetadata(title="SYNTHETIC", document_type="AMENDMENT", document_number="2/2020/NĐ-CP",
            document_year=2020, date_enacted="2020-01-01", date_effective="2020-01-02",
            issuing_authority="SYNTHETIC", amends_document_id=TARGET)
        result = processing.process_document_from_cloud(doc_id=SOURCE, law_id=SOURCE, metadata=meta,
            cs=Mock(), file_repo=files, doc_repo=repo, relationship_target_ids=configured, relationship_target_documents=supplied)
        return result, events, repo, edge_mock, logs, coll
    return run

def test_pipeline_loads_configured_target_and_nodes_before_canonical_edges(pipeline03):
    result, events, repo, edges, logs, coll = pipeline03()
    assert events == ["nodes", "edges"]
    repo.load_law.assert_called_once_with(TARGET)
    assert result["relationships"]["counts"]["canonical"] == 1
    provenance = result["relationships"]["target_diagnostics"][0]
    assert provenance["status"] == "loaded" and len(provenance["sha256"]) == 64
    assert provenance["artifact"] == TARGET + "/structured/law.json"
    assert result["indexing"]["search_ready"] is True

def test_provided_catalog_still_imports_nodes_before_edges(pipeline03):
    r, events, repo, edges, logs, coll = pipeline03(supplied={TARGET: schema_law()})
    assert events == ["nodes", "edges"]
    assert r["indexing"]["relationships"] == "completed"

@pytest.mark.parametrize("kind", ["missing", "wrong_id", "invalid_json"])
def test_target_missing_or_invalid_is_review_not_completed(pipeline03, kind):
    from app.services.cloud_storage.exceptions import StorageNotFoundError
    kw = {"repo_error": StorageNotFoundError("SYNTHETIC")} if kind == "missing" else {"target": schema_law(SOURCE) if kind == "wrong_id" else {"document": {"id": TARGET}}}
    r, events, repo, edges, logs, coll = pipeline03(**kw)
    assert r["relationships"]["target_diagnostics"][0]["status"] == "unresolved"
    assert r["relationships"]["requires_review"] and r["indexing"]["relationships"] == "review_required"
    assert r["status"] == "READY" and not r["indexing"]["search_ready"]
    edges.assert_not_called()

def test_only_explicit_target_ids_loaded_and_no_version_fallback(pipeline03):
    r, events, repo, edges, logs, coll = pipeline03(configured=[], supplied={TARGET: schema_law()})
    repo.load_law.assert_not_called(); repo.list_versions.assert_not_called()
    assert not r["indexing"]["search_ready"]
    edges.assert_not_called()

def test_invalid_configured_id_never_reaches_storage(pipeline03):
    r, events, repo, edges, logs, coll = pipeline03(configured=["../untrusted"])
    repo.load_law.assert_not_called()
    assert r["relationships"]["target_diagnostics"][0]["status"] == "unresolved"
    assert not r["indexing"]["search_ready"]

def test_relationship_storage_failure_retains_canonical_pending_diagnostics(pipeline03):
    r, events, repo, edges, logs, coll = pipeline03(storage_error=RuntimeError("SYNTHETIC_STORAGE"))
    assert len(r["relationships"]["canonical"]) == 1
    assert not r["relationships"]["storage"]["saved"]
    assert r["relationships"]["imports"][0]["report"]["pending"][0]["code"] == "RELATIONSHIP_STORAGE_FAILED"
    assert r["indexing"]["relationships"] == "failed" and r["status"] == "READY"
    edges.assert_not_called()

def test_safe_node_wrapper_cleanup_failure_does_not_override_committed_import(monkeypatch):
    from app.core import config
    from app.services import neo4j_import_service
    monkeypatch.setattr(config, "NEO4J_IMPORT_ENABLED", True)
    svc = Mock()
    svc.import_document.return_value = {"chapters": 1, "articles": 3, "clauses": 3, "points": 3}
    svc.close.side_effect = RuntimeError("SYNTHETIC_CLOSE")
    monkeypatch.setattr(neo4j_import_service, "Neo4jImportService", lambda: svc)
    monkeypatch.setattr(processing, "_log_processing", Mock())
    r = processing._import_neo4j_safe(schema_law(), TARGET, TARGET)
    assert r["imported"] is True
    svc.close.assert_called_once()

def test_explicit_caller_catalog_has_hash_provenance_and_no_repo_read(pipeline03):
    r, events, repo, edges, logs, coll = pipeline03(supplied={TARGET: schema_law()})
    repo.load_law.assert_not_called()
    provenance = r["relationships"]["target_diagnostics"][0]
    assert provenance["origin"] == "caller" and provenance["artifact"] is None
    assert len(provenance["sha256"]) == 64 and r["indexing"]["search_ready"]

def test_retry_from_current_saved_json_after_target_appears(monkeypatch):
    svc, graph = service()
    source, target = complete(amendment()), schema_law()
    processing.validate_document_json(source)
    repo = Mock()
    repo.load_law.side_effect = lambda key: copy.deepcopy(source if key == SOURCE else target)
    svc.import_document(source)
    monkeypatch.setattr(processing, "_log_processing", Mock())
    def import_edges(data, *a, **kw):
        report = svc.import_relationships_detailed(data, **kw)
        return {"enabled": True, "imported": not report["pending"], "report": report}
    monkeypatch.setattr(processing, "_import_neo4j_relationships_safe", import_edges)
    meta = DocumentMetadata(title="SYNTHETIC", document_type="AMENDMENT", document_number="2/2020/NĐ-CP",
        document_year=2020, date_enacted="2020-01-01", date_effective="2020-01-02",
        issuing_authority="SYNTHETIC", amends_document_id=TARGET)
    def retry():
        return processing.retry_document_relationships(doc_id=SOURCE, law_id=SOURCE, metadata=meta, doc_repo=repo)
    first = retry()
    assert first["imports"][0]["report"]["pending"][0]["code"] == "TARGET_NODE_MISSING"
    svc.import_document(target)
    second, third = retry(), retry()
    assert not second["requires_review"] and len(second["imports"][0]["report"]["imported"]) == 1
    assert len(third["imports"][0]["report"]["imported"]) == 1
    assert len([e for e in graph.edges if e[1] in {"AMENDS", "AMENDED_BY"}]) == 2
    assert repo.load_law.call_args_list[0].args == (SOURCE,)

def test_vector_zero_does_not_mark_indexing_completed(monkeypatch):
    from app.core import config
    from app.services import pinecone_import_service
    monkeypatch.setattr(config, "PINECONE_IMPORT_ENABLED", True)
    svc = Mock()
    svc.import_document.return_value = 0
    svc.import_document_detailed.return_value = {"successful_vectors": 0, "indexing_complete": False}
    monkeypatch.setattr(pinecone_import_service, "PineconeImportService", lambda: svc)
    monkeypatch.setattr(processing, "_log_processing", Mock())
    result = processing._import_pinecone_safe(schema_law(), TARGET, TARGET)
    assert result["imported"] is False and result["vectors"] == 0

def test_safe_relationship_wrapper_propagates_graph_failure_and_closes(monkeypatch):
    from app.core import config
    from app.services import neo4j_import_service
    monkeypatch.setattr(config, "NEO4J_IMPORT_ENABLED", True)
    svc = Mock()
    svc.import_relationships_detailed.side_effect = RuntimeError("SYNTHETIC")
    monkeypatch.setattr(neo4j_import_service, "Neo4jImportService", lambda: svc)
    monkeypatch.setattr(processing, "_log_processing", Mock())
    r = processing._import_neo4j_relationships_safe(payload(SOURCE + "-A-1", TARGET + "-A-3"), SOURCE, SOURCE)
    assert r["imported"] is False and r["error"] == "SYNTHETIC"
    svc.close.assert_called_once()

@pytest.mark.parametrize("kind", ["nodes", "relationships", "vectors", "disabled", "pending"])
def test_ready_parse_does_not_claim_indexing_success_on_failure(pipeline03, kind):
    failure = {"enabled": True, "imported": False, "error": "SYNTHETIC"}
    kw = {"nodes": failure} if kind == "nodes" else {"edges": failure} if kind == "relationships" else {"vectors": failure} if kind == "vectors" else {"nodes": {"enabled": False, "skipped": True}} if kind == "disabled" else {"edges": {"enabled": True, "imported": False, "report": {"imported": [], "pending": [{"code": "TARGET_NODE_MISSING"}], "invalid": [], "failed": [], "skipped": []}}}
    r, events, repo, edges, logs, coll = pipeline03(**kw)
    assert r["status"] == "READY" and r["indexing"]["parse"] == "completed"
    assert not r["indexing"]["search_ready"]
    if kind != "disabled":
        assert r["success"] is False
    if kind in ("nodes", "disabled"):
        edges.assert_not_called()
    if kind == "pending":
        assert r["indexing"]["relationships"] == "pending"
    assert any(call.args[1] == "indexing_summary" for call in logs.call_args_list)

def test_task02_canonical_mapping_multi_document_and_retry():
    svc, graph = service()
    source = amendment()
    canonical = contracts(detect(source), source)["canonical"][0]
    svc.import_document(source)
    pending = svc.import_relationships_detailed(canonical)
    assert len(pending["pending"]) == 1
    svc.import_document(law())
    assert len(svc.import_relationships_detailed(canonical)["imported"]) == 1
    other = "D3-2020-ND-CP"
    svc.import_document(law(other))
    second = payload(SOURCE + "-A-1", other + "-A-3a-K1-Pđ", "REPEALS", other)
    assert len(svc.import_relationships_detailed(second)["imported"]) == 1
    assert svc.import_relationships(canonical) == 1
    amendment_edges = [e for e in graph.edges if e[1] in {"AMENDS", "AMENDED_BY", "REPEALS", "REPEALED_BY"}]
    assert len(amendment_edges) == 4

def test_graph_evidence_snapshot(pipeline03, tmp_path):
    """Collect observed execution separately from expectations; both phases retained."""
    import json
    observed = {"execution": "finite fake-driver adapter; Cypher NOT executed", "cases": []}
    observed["task02_canonical_replay"] = task02_artifact_replay()
    for sl, tl, suffix_s, suffix_t in [("Article", "Article", "-A-3a", "-A-3a"),
        ("Article", "Clause", "-A-3", "-A-3-K1"), ("Clause", "Clause", "-A-3-K1", "-A-3a-K1"),
        ("Point", "Point", "-A-3a-K1-Pđ", "-A-3a-K1-Pđ")]:
        svc, graph = service()
        sid, tid = SOURCE + suffix_s, TARGET + suffix_t
        seed(graph, sid, sl, SOURCE); seed(graph, tid, tl, TARGET)
        row = {"source_id": sid, "source_label": sl, "target_id": tid, "target_label": tl,
            "expected_nodes": 2, "expected_directed_edges": 2, "expected_imported": 1}
        try:
            row["actual_imported"] = svc.import_relationships(payload(sid, tid))
        except Exception as exc:
            row["error"] = str(exc)
        row.update(actual_nodes=len(graph.nodes), actual_directed_edges=len(graph.edges), edges=sorted(graph.edges))
        observed["cases"].append(row)
    r, events, repo, edges, logs, coll = pipeline03(nodes={"enabled": True, "imported": False, "error": "SYNTHETIC"})
    observed["node_failure_pipeline"] = {"events": events, "success": r["success"], "status": r["status"], "indexing": r.get("indexing")}
    observed["pipeline_scenarios"] = {}
    from app.services.cloud_storage.exceptions import StorageNotFoundError
    for name, kw in [("valid", {}), ("provided_catalog", {"supplied": {TARGET: schema_law()}}),
        ("missing_target_json", {"repo_error": StorageNotFoundError("SYNTHETIC")}),
        ("node_failure", {"nodes": {"enabled": True, "imported": False, "error": "SYNTHETIC"}}),
        ("edge_failure", {"edges": {"enabled": True, "imported": False, "error": "SYNTHETIC"}}),
        ("vector_failure", {"vectors": {"enabled": True, "imported": False, "error": "SYNTHETIC"}})]:
        r, events, repo, edges, logs, coll = pipeline03(**kw)
        observed["pipeline_scenarios"][name] = {"events": events, "success": r["success"],
            "status": r["status"], "indexing": r.get("indexing"), "relationships": r.get("relationships")}
    svc, graph = service()
    source, target = law(SOURCE), law()
    observed["hierarchy"] = {"expected_nodes": 11, "expected_structural_edges": 10,
        "actual_counts": svc.import_document(target), "actual_nodes": len(graph.nodes),
        "actual_structural_edges": len(graph.edges), "nodes": sorted(graph.nodes.values(), key=lambda n: n["id"])}
    for name in ("missing_structural_links", "hierarchy_write_failure"):
        failing, fake = service()
        original = failing._tx_upsert_hierarchy
        if name == "missing_structural_links":
            fake.drop_link = True
        else:
            def fail(tx, chapters):
                original(tx, chapters)
                raise RuntimeError("SYNTHETIC_AFTER_ROOT")
            failing._tx_upsert_hierarchy = fail
        event = {"expected_commit": False, "expected_nodes_after_rollback": 0}
        try:
            event["claimed_counts"] = failing.import_document(law())
        except Exception as exc:
            event["error"] = str(exc)
        event.update(actual_nodes=len(fake.nodes), actual_structural_edges=len(fake.edges))
        observed[name] = event
    if hasattr(svc, "import_relationships_detailed"):
        svc.import_document(source)
        data = payload(SOURCE + "-A-3", TARGET + "-A-3")
        e = data["relationships"][0]
        data["relationships"] += [copy.deepcopy(e), {**e, "type": "UNTRUSTED"}, {**e, "target_ref": "UNKNOWN"},
            {**e, "target_ref": TARGET + "-A-99"}]
        observed["mixed_batch"] = svc.import_relationships_detailed(data)
        later = payload(SOURCE + "-A-3", TARGET + "-A-99")
        observed["retry"] = {"before": svc.import_relationships_detailed(later)}
        seed(graph, TARGET + "-A-99", "Article", TARGET)
        observed["retry"]["after"] = svc.import_relationships_detailed(later)
        observed["retry"]["again"] = svc.import_relationships_detailed(later)
        observed["retry"]["directed_amendment_edges"] = sorted(e for e in graph.edges if e[1] in {"AMENDS", "AMENDED_BY"})
        observed["wrong_labels"] = {}
        for side in ("source", "target"):
            node_id = (SOURCE if side == "source" else TARGET) + "-A-3"
            graph.nodes[node_id]["label"] = "Clause"
            observed["wrong_labels"][side] = svc.import_relationships_detailed(payload(SOURCE + "-A-3", TARGET + "-A-3"))
            graph.nodes[node_id]["label"] = "Article"
        observed["operation_pairs"] = {}
        for op in REL_BACKWARD:
            s, g = service()
            seed(g, SOURCE + "-A-3", "Article", SOURCE); seed(g, TARGET + "-A-3", "Article", TARGET)
            report = s.import_relationships_detailed(payload(SOURCE + "-A-3", TARGET + "-A-3", op))
            observed["operation_pairs"][op] = {"report": report, "edges": sorted(g.edges)}
    else:
        observed["detailed_report"] = "Unavailable in baseline; no fictitious classifications"
    path = tmp_path / "03_GRAPH.json"
    path.write_text(json.dumps(observed, ensure_ascii=False, indent=2), encoding="utf-8")
