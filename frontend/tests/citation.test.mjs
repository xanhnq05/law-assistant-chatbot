import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

import {
  buildCitationIndexMap,
  cleanChapterTitleDisplay,
  extractCitationMarkers,
  formatCitedState,
  formatContextBlock,
  formatEvidenceRole,
  formatRawScoreValue,
  formatScoreDetails,
  formatSourceVerification,
  formatSourcesSummary,
  mapMessageSources,
  partitionMessageSources,
  resolveCitationSource,
} from "../src/lib/citation.ts";

// Canonical DATA02C 4-source payload shape from ACTUAL_API_RESPONSES.json
const DATA02C_SOURCES = [
  {
    citation: "Điều 2, Khoản 3",
    score: 1.2,
    context_block:
      "Điều 2 - Đối tượng áp dụng\n    Khoản 3: Hộ kinh doanh, hộ gia đình thực hiện hành vi vi phạm hành chính quy định tại Nghị định này bị xử phạt như đối với cá nhân vi phạm.",
    law_document_type: "Nghị định",
    law_document_number: "168/2024/NĐ-CP",
    law_title: "Quy định xử phạt vi phạm hành chính về trật tự, an toàn giao thông",
    law_date_enacted: "2024-12-26",
    law_date_effective: "2025-01-01",
    law_issuing_authority: "CHÍNH PHỦ",
    chapter_number: "I",
    chapter_title: "Chương I\nNHỮNG QUY ĐỊNH CHUNG",
    article_number: "2",
    article_title: "Đối tượng áp dụng",
    clause_number: "3",
    point_number: null,
    citation_index: 1,
    cited_in_answer: true,
    evidence_role: "direct",
    score_details: {
      origin: "retrieval_hit",
      pinecone_similarity: 0.0,
      lexical_normalized_hits: 1.0,
      fusion_score: 1.2,
      rerank_score: -0.4,
    },
    source_provenance: {
      source_version: "07G2-canonical-v1",
      source_json_sha256: "c3fff5e6790a835c91dcf04e6d2c125ad0d6233dc61fe9b466e099633f510a9d",
      source_artifact: "D168-2024-ND-CP/structured/law.json",
      raw_node_id: "D168-2024-ND-CP-A-2-K3",
    },
    source_verification: {
      status: "VERIFIED",
      reason: "PINNED_ARTIFACT_PATH_AND_PASSAGES",
    },
    related_amendments: [],
  },
  {
    citation: "Điều 16, Khoản 1",
    score: 0.0,
    context_block: "Điều 16 - Bổ sung, bãi bỏ, thay thế...\n    Khoản 1: Bổ sung cụm từ...",
    law_document_type: "Nghị định",
    law_document_number: "236/2026/NĐ-CP",
    law_title: "Nghị định 236/2026/NĐ-CP",
    chapter_number: "I",
    chapter_title: "CHƯƠNG I (implicit)",
    article_number: "16",
    clause_number: "1",
    point_number: null,
    citation_index: 2,
    cited_in_answer: false,
    evidence_role: "supporting",
    score_details: {
      origin: "graph_expansion",
      pinecone_similarity: null,
      lexical_normalized_hits: null,
      fusion_score: null,
      rerank_score: null,
    },
    source_provenance: {
      source_version: null,
      source_json_sha256: "1a6718253c8602113e5a6f7211803bc38700a061440daf3268376ef2133ac33d",
      source_artifact: "D236-2026-ND-CP/structured/law.json",
      raw_node_id: "D236-2026-ND-CP-A-16-K1",
    },
    source_verification: {
      status: "VERIFIED",
      reason: "PINNED_ARTIFACT_PATH_AND_PASSAGES",
    },
    related_amendments: [],
  },
  {
    citation: "Điều 3, Khoản 2",
    score: 0.0,
    context_block: "Điều 3 - Sửa đổi, bổ sung...\n    Khoản 2: Sửa đổi tên Điều 11...",
    law_document_type: "Nghị định",
    law_document_number: "184/2025/NĐ-CP",
    law_title: "Nghị định số 184/2025/NĐ-CP",
    chapter_number: "I",
    chapter_title: "CHƯƠNG I (implicit)",
    article_number: "3",
    clause_number: "2",
    point_number: "b",
    citation_index: 3,
    cited_in_answer: true,
    evidence_role: "supporting",
    score_details: {
      origin: "graph_expansion",
      pinecone_similarity: null,
      lexical_normalized_hits: null,
      fusion_score: null,
      rerank_score: null,
    },
    source_provenance: {
      source_version: "https://vanban.chinhphu.vn/?classid=1&docid=214457",
      source_json_sha256: "40e80b7598ed285bda09b16dfa92be98695b68e6072dbd65b4357e85c9f1a88f",
      source_artifact: "D184-2025-ND-CP/structured/law.json",
      raw_node_id: "D184-2025-ND-CP-A-3-K2",
    },
    source_verification: {
      status: "VERIFIED",
      reason: "PINNED_ARTIFACT_PATH_AND_PASSAGES",
    },
    related_amendments: [],
  },
  {
    citation: "Điều 11",
    score: 0.0,
    context_block:
      "[Văn bản có hiệu lực một phần — kiểm tra các điều khoản liên quan]\nĐiều 11. Trách nhiệm của Bộ Công thương",
    law_document_type: "Nghị định",
    law_document_number: "05/2003/NĐ-CP",
    law_title: "Nghị định 05/2003/NĐ-CP",
    article_number: "11",
    citation_index: 4,
    cited_in_answer: false,
    evidence_role: "supporting",
    score_details: {
      origin: "graph_expansion",
      pinecone_similarity: null,
      lexical_normalized_hits: null,
      fusion_score: null,
      rerank_score: null,
    },
    source_provenance: {
      source_version: null,
      source_json_sha256: "9999999999999999999999999999999999999999999999999999999999999999",
      source_artifact: "D05-2003-ND-CP/structured/law.json",
      raw_node_id: "D05-2003-ND-CP-A-11",
    },
    source_verification: {
      status: "VERIFIED",
      reason: "PINNED_ARTIFACT_PATH_AND_PASSAGES",
    },
    related_amendments: [],
  },
];

// =========================================================================
// 1. FE06-A — Citation Marker Extraction & Mapping
// =========================================================================

test("FE06-A: extracts single [N], [ N ], 【N】, 【 N 】 and ignores [0], ranges, and grouped markers", () => {
  const markers = extractCitationMarkers(
    "Căn cứ [1], [ 3 ], 【5】, 【 6 】; bỏ qua [0], [1-3], [1, 2], [2,3]."
  );
  assert.deepEqual(
    markers.map((m) => ({ index: m.index, raw: m.raw })),
    [
      { index: 1, raw: "[1]" },
      { index: 3, raw: "[ 3 ]" },
      { index: 5, raw: "【5】" },
      { index: 6, raw: "【 6 】" },
    ]
  );
});

test("FE06-A: maps DATA02C [1] and [3] accurately while preserving [2] and [4] supplemental sources", () => {
  const mapped = mapMessageSources(DATA02C_SOURCES, "msg-a");
  assert.equal(mapped.length, 4);
  assert.equal(resolveCitationSource(mapped, 1)?.law_document_number, "168/2024/NĐ-CP");
  assert.equal(resolveCitationSource(mapped, 3)?.law_document_number, "184/2025/NĐ-CP");
  assert.equal(resolveCitationSource(mapped, 2)?.cited_in_answer, false);
  assert.equal(resolveCitationSource(mapped, 4)?.cited_in_answer, false);
  assert.equal(resolveCitationSource(mapped, 99), undefined);
});

test("FE06-A: sparse citation_index [1, 3, 5, 6] maps strictly by citation_index, never array position or renumbering", () => {
  const sparseRaw = [
    { citation_index: 6, citation: "Nguồn 6", context_block: "C6" },
    { citation_index: 1, citation: "Nguồn 1", context_block: "C1" },
    { citation_index: 5, citation: "Nguồn 5", context_block: "C5" },
    { citation_index: 3, citation: "Nguồn 3", context_block: "C3" },
  ];
  const mapped = mapMessageSources(sparseRaw, "msg-sparse");
  assert.deepEqual(
    mapped.map((s) => s.index),
    [6, 1, 5, 3]
  );
  assert.equal(resolveCitationSource(mapped, 5)?.citation, "Nguồn 5");
  assert.equal(resolveCitationSource(mapped, 6)?.citation, "Nguồn 6");
  assert.equal(resolveCitationSource(mapped, 2), undefined);
  assert.equal(resolveCitationSource(mapped, 4), undefined);

  // Filtering / reordering preserves citation_index
  const filtered = mapped.filter((s) => (s.index ?? 0) >= 5);
  assert.equal(buildCitationIndexMap(filtered).get(5)?.citation, "Nguồn 5");
  assert.equal(buildCitationIndexMap(filtered).get(1), undefined);
});

test("FE06-A: legacy all-missing fallback vs mixed explicit+missing payload (no collision)", () => {
  const legacy = mapMessageSources(
    [
      { citation: "Legacy A", context_block: "LA" },
      { citation: "Legacy B", context_block: "LB" },
    ],
    "msg-legacy"
  );
  assert.deepEqual(
    legacy.map((s) => ({ index: s.index, hasExplicitIndex: s.hasExplicitIndex })),
    [
      { index: 1, hasExplicitIndex: false },
      { index: 2, hasExplicitIndex: false },
    ]
  );

  // Mixed payload: explicit index 1 & 3 exist, middle item lacks citation_index -> must NOT collide with [1]/[2]
  const mixed = mapMessageSources(
    [
      { citation_index: 1, citation: "Explicit 1", context_block: "E1" },
      { citation: "Unindexed item", context_block: "U" },
      { citation_index: 3, citation: "Explicit 3", context_block: "E3" },
    ],
    "msg-mixed"
  );
  assert.deepEqual(
    mixed.map((s) => s.index),
    [1, null, 3]
  );
  assert.equal(resolveCitationSource(mixed, 1)?.citation, "Explicit 1");
  assert.equal(resolveCitationSource(mixed, 2), undefined);
  assert.equal(resolveCitationSource(mixed, 3)?.citation, "Explicit 3");
});

test("FE06R-1: legacy mapping ignores raw out-of-order `index` and uses strict 1-based array position", () => {
  // Exact reviewer reproduction: raw [{index:2, citation:"A"}, {index:1, citation:"B"}]
  const raw = [
    { index: 2, citation: "A", context_block: "Nội dung A" },
    { index: 1, citation: "B", context_block: "Nội dung B" },
  ];
  const mapped = mapMessageSources(raw, "msg-raw-order");
  assert.deepEqual(
    mapped.map((s) => ({ index: s.index, citation: s.citation })),
    [
      { index: 1, citation: "A" },
      { index: 2, citation: "B" },
    ]
  );
  assert.equal(resolveCitationSource(mapped, 1)?.citation, "A");
  assert.equal(resolveCitationSource(mapped, 2)?.citation, "B");
  assert.equal(resolveCitationSource(mapped, 3), undefined);

  // Even when unnormalized raw array is passed directly to resolveCitationSource/buildCitationIndexMap
  assert.equal(resolveCitationSource(raw, 1)?.citation, "A");
  assert.equal(resolveCitationSource(raw, 2)?.citation, "B");
});

test("FE06R-1: malformed entries do not shift legacy 1-based indices or explicit sparse indices, and mixed raw `index` never falls back", () => {
  // Legacy array with malformed slots at 0, 2, 3, 4 -> valid items at slots 1 and 5 keep 1-based indices 2 and 6!
  const legacyMalformed = [
    null,
    { index: 99, citation: "Slot 2", context_block: "C2" },
    "bad-string",
    12345,
    ["array-entry"],
    { index: 1, citation: "Slot 6", context_block: "C6" },
  ];
  const mappedLegacy = mapMessageSources(legacyMalformed, "msg-malformed-legacy");
  assert.deepEqual(
    mappedLegacy.map((s) => ({ index: s.index, citation: s.citation })),
    [
      { index: 2, citation: "Slot 2" },
      { index: 6, citation: "Slot 6" },
    ]
  );
  assert.equal(resolveCitationSource(mappedLegacy, 1), undefined);
  assert.equal(resolveCitationSource(mappedLegacy, 2)?.citation, "Slot 2");
  assert.equal(resolveCitationSource(mappedLegacy, 3), undefined);
  assert.equal(resolveCitationSource(mappedLegacy, 6)?.citation, "Slot 6");

  // Mixed explicit + missing entry carrying misleading raw `index: 2` + malformed entries
  const mixedMalformed = [
    null,
    { citation_index: 5, citation: "Explicit 5", context_block: "E5" },
    { index: 2, citation: "Missing Explicit With Raw Index", context_block: "U2" },
    "malformed",
    { citation_index: 1, citation: "Explicit 1", context_block: "E1" },
  ];
  const mappedMixed = mapMessageSources(mixedMalformed, "msg-mixed-malformed");
  assert.deepEqual(
    mappedMixed.map((s) => ({ index: s.index, citation: s.citation })),
    [
      { index: 5, citation: "Explicit 5" },
      { index: null, citation: "Missing Explicit With Raw Index" },
      { index: 1, citation: "Explicit 1" },
    ]
  );
  assert.equal(resolveCitationSource(mappedMixed, 1)?.citation, "Explicit 1");
  assert.equal(resolveCitationSource(mappedMixed, 2), undefined);
  assert.equal(resolveCitationSource(mappedMixed, 5)?.citation, "Explicit 5");
});

test("FE06-A: multi-message isolation keeps [1] scoped per messageId", () => {
  const msg1 = mapMessageSources(
    [{ citation_index: 1, citation: "Luật A", context_block: "Nội dung A" }],
    "msg-1"
  );
  const msg2 = mapMessageSources(
    [{ citation_index: 1, citation: "Luật B", context_block: "Nội dung B" }],
    "msg-2"
  );
  assert.equal(resolveCitationSource(msg1, 1)?.messageId, "msg-1");
  assert.equal(resolveCitationSource(msg1, 1)?.citation, "Luật A");
  assert.equal(resolveCitationSource(msg2, 1)?.messageId, "msg-2");
  assert.equal(resolveCitationSource(msg2, 1)?.citation, "Luật B");
});

// =========================================================================
// 2. FE06-C — Cited State & Evidence Role Independence
// =========================================================================

test("FE06-C: cited_in_answer and evidence_role are independent and partition preserves exact indices", () => {
  assert.deepEqual(formatCitedState(true), { state: "cited", label: "Được trích dẫn" });
  assert.deepEqual(formatCitedState(false), { state: "uncited", label: "Không được trích dẫn" });
  assert.deepEqual(formatCitedState(null), { state: "unknown", label: "Chưa xác định" });
  assert.deepEqual(formatCitedState(undefined), { state: "unknown", label: "Chưa xác định" });

  assert.deepEqual(formatEvidenceRole("direct"), { role: "direct", label: "Nguồn chính" });
  assert.deepEqual(formatEvidenceRole("supporting"), { role: "supporting", label: "Nguồn hỗ trợ" });
  assert.deepEqual(formatEvidenceRole(null), { role: "unknown", label: "Chưa phân loại" });

  // supporting + cited=true (DATA02C source 3) and direct + cited=false
  const mixedRoles = mapMessageSources(
    [
      ...DATA02C_SOURCES,
      {
        citation_index: 5,
        citation: "Điều 99",
        context_block: "Nội dung 99",
        cited_in_answer: false,
        evidence_role: "direct",
      },
    ],
    "msg-roles"
  );
  const { cited, supplemental, unspecified } = partitionMessageSources(mixedRoles);
  assert.deepEqual(
    cited.map((s) => s.index),
    [1, 3]
  );
  assert.deepEqual(
    supplemental.map((s) => s.index),
    [2, 4, 5]
  );
  assert.equal(unspecified.length, 0);
  // Confirm supporting+cited and direct+uncited preserved accurately
  assert.equal(cited[1].evidence_role, "supporting");
  assert.equal(supplemental[2].evidence_role, "direct");
});

test("FE06R-2: formatSourcesSummary accurately distinguishes cited, uncited, and unknown sources across all combinations", () => {
  const mk = (cited_in_answer, citation_index, evidence_role = "direct") =>
    mapMessageSources([{ citation_index, cited_in_answer, evidence_role, citation: `S${citation_index}`, context_block: "C" }])[0];

  // 1. Only cited
  const allCited = formatSourcesSummary([mk(true, 1), mk(true, 2)]);
  assert.equal(allCited.label, "2 nguồn được trích dẫn");
  assert.equal(allCited.showGroups, false);

  // 2. Only uncited (no cited sources)
  const allUncited = formatSourcesSummary([mk(false, 1), mk(false, 2)]);
  assert.equal(allUncited.label, "2 nguồn không được trích dẫn");
  assert.equal(allUncited.showGroups, false);

  // 3. Only unknown/null (must use neutral "Nguồn tham khảo", NEVER "nguồn trích dẫn")
  const allUnknown = formatSourcesSummary([mk(null, 1), mk(undefined, 2)]);
  assert.equal(allUnknown.label, "2 nguồn tham khảo");
  assert.ok(!/trích dẫn/i.test(allUnknown.label));
  assert.equal(allUnknown.showGroups, false);

  // 4. Cited + uncited
  const citedAndUncited = formatSourcesSummary([mk(true, 1), mk(false, 2), mk(true, 3), mk(false, 4)]);
  assert.equal(citedAndUncited.label, "Nguồn tham khảo: 2 được trích dẫn · 2 không được trích dẫn");
  assert.equal(citedAndUncited.showGroups, true);

  // 5. Cited + unknown
  const citedAndUnknown = formatSourcesSummary([mk(true, 1), mk(null, 2), mk(undefined, 3)]);
  assert.equal(citedAndUnknown.label, "Nguồn tham khảo: 1 được trích dẫn · 2 chưa xác định");
  assert.equal(citedAndUnknown.showGroups, true);

  // 6. Uncited + unknown (no cited sources!)
  const uncitedAndUnknown = formatSourcesSummary([mk(false, 1), mk(null, 2), mk(undefined, 3)]);
  assert.equal(uncitedAndUnknown.label, "Nguồn tham khảo: 1 không được trích dẫn · 2 chưa xác định");
  assert.ok(!/[^g] được trích dẫn/i.test(uncitedAndUnknown.label));
  assert.equal(uncitedAndUnknown.showGroups, true);

  // 7. All three buckets
  const allThree = formatSourcesSummary([mk(true, 1), mk(false, 2), mk(null, 3)]);
  assert.equal(allThree.label, "Nguồn tham khảo: 1 được trích dẫn · 1 không được trích dẫn · 1 chưa xác định");
  assert.equal(allThree.showGroups, true);
});

// =========================================================================
// 3. FE06-D — Retrieval Score Semantics (NO %, NO clamping, 0 != null)
// =========================================================================

test("FE06-D: retrieval_hit preserves 0, >1 fusion, and negative rerank without % conversion", () => {
  const res = formatScoreDetails({
    origin: "retrieval_hit",
    pinecone_similarity: 0.0,
    lexical_normalized_hits: 1.0,
    fusion_score: 1.2,
    rerank_score: -0.4,
  });
  assert.equal(res.origin, "retrieval_hit");
  assert.equal(res.originLabel, "Truy xuất trực tiếp");
  assert.equal(res.statusText, null);
  assert.deepEqual(
    res.rows.map((r) => [r.key, r.formatted]),
    [
      ["pinecone_similarity", "0"],
      ["lexical_normalized_hits", "1"],
      ["fusion_score", "1.2"],
      ["rerank_score", "-0.4"],
    ]
  );
  for (const row of res.rows) {
    assert.ok(!row.formatted.includes("%"), "Raw score must never include %");
  }
  assert.equal(formatRawScoreValue(-0), "0");
});

test("FE06R-3: formatRawScoreValue never rounds small non-zero scores to '0' and preserves sign, scale, and exact zero", () => {
  assert.equal(formatRawScoreValue(0), "0");
  assert.equal(formatRawScoreValue(-0), "0");
  assert.equal(formatRawScoreValue(0.00001), "1e-5");
  assert.notEqual(formatRawScoreValue(0.00001), "0");
  assert.equal(formatRawScoreValue(-0.0000123), "-1.23e-5");
  assert.equal(formatRawScoreValue(0.00015), "0.00015");
  assert.equal(formatRawScoreValue(1e-9), "1e-9");
  assert.equal(formatRawScoreValue(1.2), "1.2");
  assert.equal(formatRawScoreValue(-0.4), "-0.4");

  const smallScores = formatScoreDetails({
    origin: "retrieval_hit",
    pinecone_similarity: 0.00001,
    lexical_normalized_hits: 0,
    fusion_score: 1.25,
    rerank_score: -0.000025,
  });
  assert.deepEqual(
    smallScores.rows.map((r) => [r.key, r.formatted]),
    [
      ["pinecone_similarity", "1e-5"],
      ["lexical_normalized_hits", "0"],
      ["fusion_score", "1.25"],
      ["rerank_score", "-2.5e-5"],
    ]
  );
  for (const row of smallScores.rows) {
    assert.ok(!row.formatted.includes("%"));
  }
});

test("FE06R-4: formatContextBlock preserves full legal content, order, and Điều/Khoản/Điểm markers losslessly", () => {
  const longMultilineContext = [
    "[Văn bản có hiệu lực một phần — cần đối chiếu sửa đổi]",
    "Nghị định 168/2024/NĐ-CP",
    "Chương II - Quy định xử phạt",
    "Điều 7. Xử phạt người điều khiển xe mô tô, xe gắn máy",
    "Khoản 4: Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi sau đây:",
    "  tiếp nối nội dung khoản 4 trên dòng tiếp theo.",
    "a) Không chấp hành hiệu lệnh của đèn tín hiệu giao thông;",
    "  ngoại trừ trường hợp có người điều khiển giao thông hướng dẫn.",
    "b) Đi ngược chiều của đường một chiều;",
    "đ) Điều khiển xe chạy quá tốc độ quy định trên 20 km/h.",
    "",
    "Cơ quan ban hành: CHÍNH PHỦ",
    "Ngày có hiệu lực: 2025-01-01",
    "",
    "Đoạn ghi chú bổ sung dòng 1",
    "Đoạn ghi chú bổ sung dòng 2 kéo dài rất nhiều ký tự để kiểm tra không cắt xén nội dung pháp lý.",
  ].join("\n");

  const formatted = formatContextBlock(longMultilineContext);
  assert.equal(formatted.notice, "Văn bản có hiệu lực một phần — cần đối chiếu sửa đổi");
  assert.equal(formatted.title, "Nghị định 168/2024/NĐ-CP");

  // Reconstruct all emitted lines in exact order and compare 1-to-1 with original non-empty lines
  const reconstructedLines = [];
  if (formatted.notice) reconstructedLines.push(`[${formatted.notice}]`);
  if (formatted.title) reconstructedLines.push(formatted.title);
  for (const item of formatted.content) {
    const combined = `${item.label ?? ""}${item.text}`;
    for (const part of combined.split("\n")) {
      reconstructedLines.push(part);
    }
  }
  const expectedLines = longMultilineContext
    .split(/\r\n?|\n/)
    .map((l) => l.trim())
    .filter(Boolean);

  assert.deepEqual(reconstructedLines, expectedLines);

  // Notice-only context preserves notice cleanly
  const noticeOnly = formatContextBlock("[Văn bản đang cập nhật]");
  assert.equal(noticeOnly.notice, "Văn bản đang cập nhật");
  assert.equal(noticeOnly.content.length, 0);
});

test("FE06-D: parent_projection, graph_expansion unscored, unavailable and missing score_details", () => {
  const parentProj = formatScoreDetails({
    origin: "parent_projection",
    pinecone_similarity: 0.781234,
    lexical_normalized_hits: null,
    fusion_score: 0.91,
    rerank_score: null,
  });
  assert.equal(parentProj.originLabel, "Điểm từ cấp cha");
  assert.ok(parentProj.note && parentProj.note.includes("đơn vị cha"));
  assert.deepEqual(
    parentProj.rows.map((r) => [r.key, r.formatted]),
    [
      ["pinecone_similarity", "0.7812"],
      ["fusion_score", "0.91"],
    ]
  );

  const graphExp = formatScoreDetails({
    origin: "graph_expansion",
    pinecone_similarity: null,
    lexical_normalized_hits: null,
    fusion_score: null,
    rerank_score: null,
  });
  assert.equal(graphExp.originLabel, "Mở rộng đồ thị");
  assert.equal(graphExp.statusText, "Chưa được chấm điểm");
  assert.equal(graphExp.rows.length, 0);

  const unavail = formatScoreDetails({ origin: "unavailable" });
  assert.equal(unavail.originLabel, "Chưa rõ nguồn điểm");
  assert.equal(unavail.statusText, "Chưa rõ nguồn điểm");

  const missing = formatScoreDetails(undefined);
  assert.equal(missing.originLabel, "Chưa rõ nguồn điểm");
  assert.equal(missing.statusText, "Chưa rõ nguồn điểm");
});

// =========================================================================
// 4. FE06-E — Source Verification & Provenance Independence
// =========================================================================

test("FE06-E: source_verification handles VERIFIED, UNVERIFIED, MISMATCH, missing, unknown, and never infers VERIFIED from provenance", () => {
  const verified = formatSourceVerification({
    status: "VERIFIED",
    reason: "PINNED_ARTIFACT_PATH_AND_PASSAGES",
  });
  assert.equal(verified.kind, "verified");
  assert.equal(verified.label, "Đã đối chiếu nguồn");
  assert.equal(verified.isWarning, false);
  assert.match(verified.explanation, /không khẳng định hiệu lực hiện hành/i);

  const unverified = formatSourceVerification({
    status: "UNVERIFIED",
    reason: "PINNED_ARTIFACT_UNAVAILABLE",
  });
  assert.equal(unverified.kind, "unverified");
  assert.equal(unverified.label, "Chưa xác minh nguồn");
  assert.equal(unverified.isWarning, false);
  assert.match(unverified.explanation, /không đồng nghĩa nội dung nguồn là sai/i);

  const mismatch = formatSourceVerification({
    status: "MISMATCH",
    reason: "PASSAGE_HASH_MISMATCH",
  });
  assert.equal(mismatch.kind, "mismatch");
  assert.equal(mismatch.label, "Nội dung nguồn không khớp dữ liệu");
  assert.equal(mismatch.isWarning, true);
  assert.ok(!mismatch.label.includes("Đã đối chiếu"));

  // Provenance present, source_verification absent -> MUST NOT infer VERIFIED
  const [provOnly] = mapMessageSources(
    [
      {
        citation_index: 1,
        citation: "Điều 5",
        context_block: "Nội dung 5",
        source_provenance: {
          source_version: null,
          source_doc_sha256: "abcdef",
          source_artifact: "D168/law.json",
        },
      },
    ],
    "msg-prov-only"
  );
  const missingVer = formatSourceVerification(provOnly.source_verification);
  assert.equal(missingVer.kind, "missing");
  assert.equal(missingVer.label, "Chưa có thông tin xác minh nguồn");

  const unknownStatus = formatSourceVerification({
    status: "FUTURE_STATUS",
    reason: "CUSTOM_REASON_X",
  });
  assert.equal(unknownStatus.kind, "unknown");
  assert.match(unknownStatus.reasonLabel ?? "", /CUSTOM_REASON_X/);
});

test("FE06-B: cleanChapterTitleDisplay strips (implicit) and redundant chapter prefix cleanly", () => {
  assert.equal(cleanChapterTitleDisplay("CHƯƠNG I (implicit)", "I"), undefined);
  assert.equal(cleanChapterTitleDisplay("CHƯƠNG I (implicit)"), "CHƯƠNG I");
  assert.equal(
    cleanChapterTitleDisplay("Chương I\nNHỮNG QUY ĐỊNH CHUNG", "I"),
    "NHỮNG QUY ĐỊNH CHUNG"
  );
});

// =========================================================================
// 5. Real Component SSR Verification (AnswerRenderer & CitationPreviewPanel)
// =========================================================================

let vite;
let AnswerRenderer;
let CitationProvider;
let CitationPreviewPanel;
let useCitation;

before(async () => {
  vite = await createServer({
    root: fileURLToPath(new URL("..", import.meta.url)),
    configFile: false,
    envDir: false,
    optimizeDeps: { noDiscovery: true },
    server: { middlewareMode: true, ws: false, watch: null },
  });
  ({ AnswerRenderer } = await vite.ssrLoadModule("/src/components/chat/AnswerRenderer.tsx"));
  ({ CitationProvider, useCitation } = await vite.ssrLoadModule(
    "/src/components/chat/CitationContext.tsx"
  ));
  ({ CitationPreviewPanel } = await vite.ssrLoadModule(
    "/src/components/chat/CitationPreviewPanel.tsx"
  ));
});

after(async () => {
  await vite?.close();
});

test("SSR AnswerRenderer: maps [1], [ 3 ], 【5】 via explicit citation_index in paragraphs, lists, and tables; marks [2] as unmapped", () => {
  const sparse = mapMessageSources(
    [
      { citation_index: 1, law_title: "Luật Một", citation: "Điều 1", context_block: "C1" },
      { citation_index: 3, law_title: "Luật Ba", citation: "Điều 3", context_block: "C3" },
      { citation_index: 5, law_title: "Luật Năm", citation: "Điều 5", context_block: "C5" },
    ],
    "msg-ssr-1"
  );
  const markdown = [
    "Đoạn văn có [1] và [ 3 ] và [2].",
    "",
    "- Mục danh sách có 【5】 và [0] nguyên văn.",
    "",
    "| Cột A | Cột B |",
    "| --- | --- |",
    "| Giá trị 【 3 】 | Thiếu [99] |",
  ].join("\n");

  const html = renderToStaticMarkup(
    createElement(
      CitationProvider,
      null,
      createElement(AnswerRenderer, { text: markdown, sources: sparse, messageId: "msg-ssr-1" })
    )
  );

  assert.match(html, /Luật Một[^>]*>\[1\]<\/button>/);
  assert.match(html, /Luật Ba[^>]*>\[ 3 \]<\/button>/);
  assert.match(html, /Luật Năm[^>]*>【5】<\/button>/);
  assert.match(html, /Luật Ba[^>]*>【 3 】<\/button>/);
  assert.match(html, /missing[^>]*title="Nguồn \[2\]: Chưa có thông tin nguồn"[^>]*>\[2\]<\/button>/);
  assert.match(html, /missing[^>]*title="Nguồn \[99\]: Chưa có thông tin nguồn"[^>]*>\[99\]<\/button>/);
  // [0] stays plain text, never a citation button
  assert.doesNotMatch(html, /<button[^>]*>\[0\]<\/button>/);
  assert.match(html, /và \[0\] nguyên văn/);
});

test("SSR CitationPreviewPanel: renders MISMATCH alert at top level, point_number, collapsed tech details, ZERO % relevance and ZERO link on source_artifact", () => {
  // 1. Closed panel renders accessible hidden dialog
  const closedHtml = renderToStaticMarkup(
    createElement(CitationProvider, null, createElement(CitationPreviewPanel))
  );
  assert.match(closedHtml, /role="dialog"/);
  assert.match(closedHtml, /aria-hidden="true"/);

  // 2. Open DATA02C retrieval_hit source (score: 1.2, VERIFIED)
  const [src1, , src3] = mapMessageSources(DATA02C_SOURCES, "msg-ssr-open");
  const openHtml = renderToStaticMarkup(
    createElement(
      CitationProvider,
      { initialActive: src1 },
      createElement(CitationPreviewPanel)
    )
  );
  assert.match(openHtml, /\[1\]/);
  assert.match(openHtml, /Nguồn chính/);
  assert.match(openHtml, /Được trích dẫn/);
  assert.match(openHtml, /Đã đối chiếu nguồn/);
  assert.match(openHtml, /Đoạn căn cứ pháp luật/);
  assert.doesNotMatch(openHtml, /Toàn văn/);
  assert.doesNotMatch(openHtml, /Độ liên quan/);
  assert.doesNotMatch(openHtml, /120\.0%/);
  assert.match(openHtml, /aria-expanded="false"[^>]*>.*Chi tiết kỹ thuật/);
  assert.doesNotMatch(openHtml, /<a\b[^>]*href/i);

  // 3. Open source with point_number ("b") + supporting + cited_in_answer=true
  const src3Html = renderToStaticMarkup(
    createElement(
      CitationProvider,
      { initialActive: src3 },
      createElement(CitationPreviewPanel)
    )
  );
  assert.match(src3Html, /Điểm b/);
  assert.match(src3Html, /Nguồn hỗ trợ/);
  assert.match(src3Html, /Được trích dẫn/);

  // 4. Open MISMATCH source: top-level role="alert" warning, never labeled VERIFIED
  const [mismatchSource] = mapMessageSources(
    [
      {
        ...DATA02C_SOURCES[0],
        source_verification: {
          status: "MISMATCH",
          reason: "PASSAGE_HASH_MISMATCH",
        },
      },
    ],
    "msg-mismatch"
  );
  const mismatchHtml = renderToStaticMarkup(
    createElement(
      CitationProvider,
      { initialActive: mismatchSource },
      createElement(CitationPreviewPanel)
    )
  );
  assert.match(mismatchHtml, /role="alert"/);
  assert.match(mismatchHtml, /Nội dung nguồn không khớp dữ liệu/);
  assert.doesNotMatch(mismatchHtml, /Đã đối chiếu nguồn/);
  assert.equal(typeof useCitation, "function");
});
