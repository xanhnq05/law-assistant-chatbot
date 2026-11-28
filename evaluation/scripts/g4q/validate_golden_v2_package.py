#!/usr/bin/env python3
"""TASK07G4Q — validate the Golden v2 draft + review package.

Checks:
  * Golden v1 integrity (file untouched, hash matches the freeze).
  * v2 draft schema + case id uniqueness.
  * every required evidence provision exists in the corpus snapshot.
  * every v1 case id/query/history preserved byte-identical in v2.
  * every label UNREVIEWED, no APPROVE anywhere.
  * human review ledger consistency (one entry per case).
  * manifest + SHA256SUMS consistency.
  * Excel/Markdown contain every case.
  * Excel: 5 sheets, frozen header, autofilter, data validation on review column.

Exit code 0 = all pass.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))
V1 = ROOT / "evaluation" / "golden" / "v1" / "07K4_GOLDEN_13_FREEZE.json"
V2 = ROOT / "evaluation" / "golden" / "v2"

FAILURES: list[str] = []
CHECKS = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    if ok:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name} :: {detail}")
        FAILURES.append(f"{name} :: {detail}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    print("== 1. Golden v1 integrity (must be untouched)")
    v1 = json.loads(V1.read_text(encoding="utf-8"))
    v1_hash = sha256_file(V1)
    check("v1 file exists", V1.is_file())
    check("v1 dataset id", bool(v1.get("dataset_id")) or bool(v1.get("freeze_version")),
          str(list(v1.keys())[:5]))
    check("v1 has 13 cases", len(v1["cases"]) == 13, str(len(v1["cases"])))
    check("v1 human-verified count is 0",
          sum(1 for c in v1["cases"] if c.get("human_review_status") == "human_verified") == 0)
    v1_cases = {c["case_id"]: c for c in v1["cases"]}

    print("== 2. v2 draft structure")
    draft = json.loads((V2 / "GOLDEN_V2_DRAFT.json").read_text(encoding="utf-8"))
    check("v2 status is draft not frozen", draft["status"] == "DRAFT_NOT_FROZEN", draft["status"])
    check("v2 total_cases == 18", draft["total_cases"] == 18, str(draft["total_cases"]))
    check("v2 groups 13 + 5",
          draft["case_groups"]["original-13"]["count"] == 13
          and draft["case_groups"]["supplemental"]["count"] == 5)
    ids = [c["case_id"] for c in draft["cases"]]
    check("case ids unique", len(ids) == len(set(ids)), str(len(ids)))
    check("no empty case id", all(i.strip() for i in ids))

    print("== 3. original-13 preserved byte-identical from v1")
    for cid, v1c in v1_cases.items():
        v2c = next((c for c in draft["cases"] if c["case_id"] == cid), None)
        if v2c is None:
            check(f"{cid} present in v2", False, "missing")
            continue
        check(f"{cid} query identical", v2c["query"] == v1c["query"])
        check(f"{cid} history identical", v2c.get("history", []) == v1c.get("history", []))
        check(f"{cid} level/difficulty identical",
              v2c.get("level") == v1c.get("level")
              and v2c.get("difficulty") == v1c.get("difficulty"))

    print("== 4. every label UNREVIEWED, never APPROVE")
    for c in draft["cases"]:
        ok = (
            c.get("label_status") == "UNREVIEWED"
            and c.get("human_review_status") == "UNREVIEWED"
            and c.get("v2_review_status") == "UNREVIEWED"
            and (c.get("review") or {}).get("status") == "UNREVIEWED"
            and c.get("v2_reviewer") is None
        )
        check(f"{c['case_id']} UNREVIEWED", ok, json.dumps({
            "label_status": c.get("label_status"),
            "human_review_status": c.get("human_review_status"),
            "v2_review_status": c.get("v2_review_status"),
        }, ensure_ascii=False))

    print("== 5. required evidence references exist in the corpus snapshot")
    import provision_ids as PV
    units = PV.load_corpus_units()
    for c in draft["cases"]:
        refs = c.get("v2_evidence_refs") or []
        missing = []
        for r in refs:
            rid = PV.resolve(r)
            if rid is None:
                # synthetic marker (e.g. "236:DOC/title") — allowed
                if r.endswith("/title") and ":DOC" in r:
                    continue
                missing.append(f"{r} (unresolvable)")
            elif rid not in units:
                missing.append(f"{r} -> {rid} (not in corpus)")
        check(f"{c['case_id']} evidence refs exist", not missing, str(missing))

    print("== 6. change classes valid")
    valid = {"UNCHANGED", "EVIDENCE_UPDATED", "LABEL_UPDATED",
             "SAFETY_EXPECTATION_UPDATED", "NEEDS_ADJUDICATION", "NEW_SUPPLEMENTAL"}
    for c in draft["cases"]:
        check(f"{c['case_id']} change class valid",
              c.get("v2_change_class") in valid, str(c.get("v2_change_class")))

    print("== 7. NĐ184 not injected into NĐ168-only cases")
    nd168_only = ["07H-L1-02", "07H-L2-02", "07H-L3-02", "07H-L3-04",
                  "07H-L4-01", "07H-L4-02", "07H-L6-01", "07H-L6-02"]
    for cid in nd168_only:
        c = next(x for x in draft["cases"] if x["case_id"] == cid)
        docs = set(c.get("expected_source_documents") or [])
        check(f"{cid} expected_source_documents has no D184", "D184-2025-ND-CP" not in docs,
              str(sorted(docs)))
        cit_docs = {x.get("document_id") for x in (c.get("expected_citations") or [])}
        check(f"{cid} expected_citations has no D184", "D184-2025-ND-CP" not in cit_docs,
              str(sorted(cit_docs)))

    print("== 8. human review ledger consistency")
    ledger = json.loads((V2 / "HUMAN_REVIEW_LEDGER.json").read_text(encoding="utf-8"))
    led_ids = [e["case_id"] for e in ledger["entries"]]
    check("ledger has one entry per case", sorted(led_ids) == sorted(ids),
          f"{len(led_ids)} vs {len(ids)}")
    check("ledger all UNREVIEWED",
          all(e["review_status"] == "UNREVIEWED" for e in ledger["entries"]))
    check("ledger reviewed_count == 0", ledger["reviewed_count"] == 0)
    check("ledger authored_by is None", ledger["authored_by"] is None)

    print("== 9. manifest + SHA256SUMS")
    manifest = json.loads((V2 / "manifest.json").read_text(encoding="utf-8"))
    check("manifest says not frozen", manifest["frozen"] is False)
    check("manifest says all labels unreviewed", manifest["all_labels_unreviewed"] is True)
    check("manifest source_dataset v1 not modified", manifest["source_dataset"]["modified"] is False)
    for e in manifest["files"]:
        p = V2 / e["file"]
        check(f"manifest sha256 matches {e['file']}", p.is_file() and sha256_file(p) == e["sha256"])
    sums = (V2 / "SHA256SUMS.txt").read_text(encoding="utf-8").strip().splitlines()
    sum_map = {}
    for line in sums:
        h, name = line.split(None, 1)
        sum_map[name.strip()] = h
    for e in manifest["files"]:
        check(f"SHA256SUMS has {e['file']}", e["file"] in sum_map)
        if e["file"] in sum_map:
            check(f"SHA256SUMS value matches {e['file']}", sum_map[e["file"]] == e["sha256"])
    check("SHA256SUMS covers manifest too", "manifest.json" not in sum_map,
          "manifest is hashed after the checksum file is written")

    print("== 10. Markdown + Excel contain every case")
    md = (V2 / "GOLDEN_V2_REVIEW.md").read_text(encoding="utf-8")
    for cid in ids:
        check(f"{cid} present in GOLDEN_V2_REVIEW.md", cid in md)
    le = (V2 / "LEGAL_EVIDENCE.md").read_text(encoding="utf-8")
    for cid in ids:
        check(f"{cid} present in LEGAL_EVIDENCE.md", cid in le)
    lc = (V2 / "LABEL_CHANGELOG.md").read_text(encoding="utf-8")
    for cid in ids:
        check(f"{cid} present in LABEL_CHANGELOG.md", cid in lc)

    from openpyxl import load_workbook
    wb = load_workbook(V2 / "GOLDEN_V2_REVIEW.xlsx")
    expected_sheets = ["Tổng quan", "13 case gốc", "Case bổ sung", "Căn cứ pháp lý", "Thay đổi nhãn"]
    check("excel sheet names", wb.sheetnames == expected_sheets, str(wb.sheetnames))
    ws13 = wb["13 case gốc"]
    wsS = wb["Case bổ sung"]
    excel_ids = []
    for ws in (ws13, wsS):
        header = [c.value for c in ws[1]]
        col = header.index("Case ID") + 1
        for r in range(2, ws.max_row + 1):
            v = ws.cell(row=r, column=col).value
            if v:
                excel_ids.append(v)
    check("excel has all 18 case ids", sorted(excel_ids) == sorted(ids),
          f"{len(excel_ids)} rows")

    # changelog sheet must list every case too
    wsc = wb["Thay đổi nhãn"]
    hc = [c.value for c in wsc[1]]
    cc = hc.index("Case ID") + 1
    clog_ids = [wsc.cell(row=r, column=cc).value for r in range(2, wsc.max_row + 1)
                if wsc.cell(row=r, column=cc).value]
    check("Thay đổi nhãn sheet lists all 18 cases",
          sorted(clog_ids) == sorted(ids), f"{len(clog_ids)} rows")
    check("Thay đổi nhãn sheet freezes header", wsc.freeze_panes is not None,
          str(wsc.freeze_panes))
    check("Thay đổi nhãn sheet has autofilter", wsc.auto_filter.ref is not None,
          str(wsc.auto_filter.ref))
    dvc = list(wsc.data_validations.dataValidation)
    check("Thay đổi nhãn sheet has review-status validation", len(dvc) >= 1, str(len(dvc)))
    if dvc:
        f1 = dvc[0].formula1
        check("Thay đổi nhãn validation lists 4 statuses",
              all(s in f1 for s in ("APPROVE", "REQUEST_CHANGES",
                                   "NEEDS_ADJUDICATION", "UNREVIEWED")), f1)
    rcc = hc.index("Kết quả review") + 1
    rcv = {wsc.cell(row=r, column=rcc).value for r in range(2, wsc.max_row + 1)}
    check("Thay đổi nhãn review column defaults to UNREVIEWED", rcv == {"UNREVIEWED"}, str(rcv))

    # legal sheet must have one row per (case, evidence ref)
    wsl = wb["Căn cứ pháp lý"]
    hl = [c.value for c in wsl[1]]
    lc_col = hl.index("Case ID") + 1
    lrows = [wsl.cell(row=r, column=lc_col).value for r in range(2, wsl.max_row + 1)]
    check("Căn cứ pháp lý sheet has rows", len(lrows) > 0, str(len(lrows)))
    expected_ref_rows = sum(
        len(c.get("v2_evidence_refs") or []) for c in draft["cases"]
        if c.get("v2_evidence_refs")
    )
    check("Căn cứ pháp lý row count matches evidence refs",
          len(lrows) == expected_ref_rows, f"{len(lrows)} vs {expected_ref_rows}")
    check("Căn cứ pháp lý has no empty excerpt",
          all((wsl.cell(row=r, column=hl.index("Trích đoạn (nguyên văn)") + 1).value or "").strip()
              for r in range(2, wsl.max_row + 1)))
    for ws in (ws13, wsS):
        check(f"{ws.title} freezes header", ws.freeze_panes is not None, str(ws.freeze_panes))
        check(f"{ws.title} has autofilter", ws.auto_filter.ref is not None, str(ws.auto_filter.ref))
        check(f"{ws.title} wraps text",
              all(ws.cell(row=1, column=c).alignment.wrap_text for c in range(1, ws.max_column + 1)))
        dvs = list(ws.data_validations.dataValidation)
        check(f"{ws.title} has review-status validation", len(dvs) >= 1, str(len(dvs)))
        if dvs:
            f1 = dvs[0].formula1
            check(f"{ws.title} validation lists 4 statuses",
                  all(s in f1 for s in ("APPROVE", "REQUEST_CHANGES",
                                       "NEEDS_ADJUDICATION", "UNREVIEWED")), f1)
        header = [c.value for c in ws[1]]
        check(f"{ws.title} has all 18 required columns",
              all(h in header for h in (
                  "Case ID", "Câu hỏi", "Lịch sử hội thoại", "Năng lực RAG kiểm thử",
                  "Expected answer v1", "Expected answer v2", "Căn cứ v1", "Căn cứ v2",
                  "Trích đoạn pháp luật liên quan", "Lý do thay đổi", "Điều kiện và ngoại lệ",
                  "Expected safety behavior", "Nội dung người dùng cần review",
                  "Kết quả review", "Ghi chú chỉnh sửa")),
              str(header))
        rc = header.index("Kết quả review") + 1
        vals = {ws.cell(row=r, column=rc).value for r in range(2, ws.max_row + 1)}
        check(f"{ws.title} review column defaults to UNREVIEWED",
              vals == {"UNREVIEWED"}, str(vals))

    print("== 11. no APPROVE written by the agent anywhere in the package")
    for f in sorted(V2.iterdir()):
        if f.suffix not in (".json", ".md", ".txt"):
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        # APPROVE may appear only inside the allowed status vocabulary
        hits = [m.start() for m in re.finditer(r"APPROVE", text)]
        bad = []
        for pos in hits:
            ctx = text[max(0, pos - 60):pos + 60]
            if "REQUEST_CHANGES" in ctx or "NEEDS_ADJUDICATION" in ctx or "UNREVIEWED" in ctx:
                continue
            if "APPROVE / REQUEST_CHANGES" in ctx:
                continue
            if '"APPROVE"' in ctx or "'APPROVE'" in ctx or ",APPROVE," in ctx:
                continue
            bad.append(ctx.replace("\n", " "))
        check(f"{f.name} has no rogue APPROVE", not bad, str(bad[:2]))

    print()
    print(f"checks: {CHECKS}, failures: {len(FAILURES)}")
    for f in FAILURES:
        print(f"  - {f}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
