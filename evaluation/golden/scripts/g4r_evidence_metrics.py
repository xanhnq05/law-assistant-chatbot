"""Score frozen G4R evidence against stored B4, B5 and B6 receipts."""
import re
import unicodedata


VERSION = "g4r-evidence-receipt-v2"
_DISPLAY_HEADER = re.compile(
    r"^\s*(?:Cơ quan ban hành:|Chương\s+[\dIVX]+\s*:|Điều\s+\d+\w*\s*:|"
    r"Quan hệ pháp lý:|Quan hệ sửa đổi:|Các quan hệ sửa đổi:|(?:Nghị định|Thông tư|Luật) \S+\s+-\s+)",
    re.I,
)


def _norm(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+", text, re.UNICODE))


def _legal_body(item):
    if isinstance(item.get("legal_segments"), list):
        return [p["text"] for p in item["legal_segments"] if p.get("node_id") and p.get("text")]
    body = []
    for line in item.get("text", "").splitlines():
        if re.match(r"\s*(?:Quan hệ pháp lý|Quan hệ sửa đổi|Các quan hệ sửa đổi|Quan hệ sửa đổi/bổ sung)", line, re.I):
            break
        if not line.strip() or line.lstrip().startswith("[") or _DISPLAY_HEADER.match(line):
            continue
        if re.fullmatch(r"\s*[-•]\s+(?:AMENDS|AMENDED_BY|ADDS|ADDED_IN|REPLACES|REPLACED_BY|REPEALS|REPEALED_BY)\b.*", line):
            continue
        if re.fullmatch(r"\s*[a-f0-9]{64}\s*", line):
            continue
        body.append(re.sub(r"^\s*(?:Nội dung|Khoản\s+\w+)\s*:\s*", "", line, flags=re.I))
    return ["\n".join(body)]


def _path_ids(stable):
    return {str(stable[k]) for k in ("article_id", "clause_id", "point_id") if stable.get(k)}


def _trace_ids(values):
    return {str(value).rsplit(":", 1)[-1] for value in values if value}


def score_case_evidence(case, response):
    stats = ((response.get("debug") or {}).get("legal_context") or {}).get("stats") or {}
    trace, selection, receipt = (stats.get(key) or {} for key in ("retrieval_trace", "selection", "b6_admission"))
    passages = {p["provision_id"]: p for p in case.get("exact_required_passages") or []}
    expected = set(passages)
    final = _trace_ids(trace.get("final_ids") or [])
    candidates = _trace_ids(trace.get("union_ids") or []) | final
    by_id = {row["evidence_id"]: row.get("stable_id") or {} for row in selection.get("ordering") or []}
    b5 = set().union(*(_path_ids(stable) for stable in by_id.values()))
    b6, text_hits, documents = set(), set(), set()
    sent = []
    context = receipt.get("context_text") or ""
    for item in receipt.get("items") or []:
        eid = item.get("evidence_id")
        index, body = item.get("citation_index"), item.get("text")
        if not (receipt.get("invoked") is True and item.get("sent") is True and item.get("state") == "full"
                and type(index) is int and index > 0 and isinstance(body, str) and body
                and re.search(r"(?:^|\n)\[" + str(index) + r"\] " + re.escape(body) + r"(?=\n\n---\n\n|\Z)", context)):
            continue
        stable = by_id.get(eid) or {}
        owner = stable.get("document_id")
        if not owner:
            continue
        b6.update(_path_ids(stable))
        documents.add(owner)
        sent.append({"evidence_id": eid, "citation_index": index, "document_id": owner,
                     "stable_ids": sorted(_path_ids(stable))})
        normalized = [_norm(section) for section in _legal_body(item)]
        for pid, passage in passages.items():
            # A document's annotation can name other owners. Only a same-owner
            # legal quotation can be a passage hit.
            if not pid.startswith(owner + "-A-"):
                continue
            wanted = _norm(passage.get("text") or "")
            if wanted and any(f" {wanted} " in f" {section} " for section in normalized):
                text_hits.add(pid)
    covered = (expected & b6) | text_hits
    wanted_documents = set(case.get("expected_document_ids") or [])
    return {
        "metric_version": VERSION,
        "expected_count": len(expected),
        "expected_documents": sorted(wanted_documents),
        "B4_candidate_id_hits": sorted(expected & candidates),
        "B4_final_id_hits": sorted(expected & final),
        "B4_expanded_point_id_hits": sorted(expected & _trace_ids(trace.get("point_ids") or [])),
        "B5_ordered_id_hits": sorted(expected & b5),
        "B6_delivered_id_hits": sorted(expected & b6),
        "B6_legal_text_hits": sorted(text_hits),
        "B6_covered": sorted(covered),
        "B6_missing": sorted(expected - covered),
        "B6_document_hits": sorted(documents & wanted_documents),
        "B6_delivered_items": sent,
        "B6_sufficient": bool(expected) and expected <= covered,
        "missing_stage": {pid: "B6_NOT_SENT" if pid in b5 else "B5_NOT_ORDERED" if pid in candidates
                          else "B4_ID_NOT_OBSERVED" for pid in sorted(expected - covered)},
        "text_method": "receipt_segments" if any("legal_segments" in item for item in receipt.get("items") or [])
                       else "legacy_receipt_body_without_display_headers",
    }
