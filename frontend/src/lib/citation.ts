/**
 * FE06 — Canonical Citation Mapping, Score Semantics & Source Provenance Helpers
 * Strictly aligned with Backend DATA02C `FE06_CONTRACT.md`.
 *
 * Key invariants:
 * - `citation_index` is scoped to a single assistant message.
 * - Single markers `[N]` and `【N】` (with optional inner whitespace) map strictly by
 *   `source.citation_index`, never by array position when explicit indices exist.
 * - Legacy 1-based fallback applies ONLY when ALL sources of a message lack explicit
 *   `citation_index`. Mixed payloads prioritize explicit indices without fabricating colliding indices.
 * - `cited_in_answer` and `evidence_role` are strictly independent.
 * - Retrieval scores from `score_details` are displayed as raw values by origin —
 *   NEVER converted to relevance percentages (`score * 100`) or progress bars.
 * - `source_verification` is strictly independent from `source_provenance` existence
 *   and from answer-level B7 `verification`.
 */

export type ScoreOrigin =
  | "retrieval_hit"
  | "parent_projection"
  | "graph_expansion"
  | "unavailable";

export interface ScoreDetails {
  origin?: ScoreOrigin | string | null;
  pinecone_similarity?: number | null;
  lexical_normalized_hits?: number | null;
  fusion_score?: number | null;
  rerank_score?: number | null;
}

export interface SourceProvenance {
  source_version?: string | null;
  source_json_sha256?: string | null;
  source_artifact?: string | null;
  raw_node_id?: string | null;
  /** Legacy non-attested provenance field per DATA02C FE06_CONTRACT.md */
  source_doc_sha256?: string | null;
  [key: string]: unknown;
}

export type SourceVerificationStatus = "VERIFIED" | "UNVERIFIED" | "MISMATCH";

export interface SourceVerification {
  status?: SourceVerificationStatus | string | null;
  reason?: string | null;
}

export type EvidenceRole = "direct" | "supporting";

/**
 * Private symbol branding objects normalized by `mapMessageSources()`.
 * Because JSON / API payloads can never carry a private Symbol, raw `index`
 * fields on unnormalized backend payloads can never be mistaken for resolved
 * legacy indices.
 */
const NORMALIZED_SOURCE_BRAND: unique symbol = Symbol("fe06.normalizedCitationSource");

export interface CitationSource {
  [NORMALIZED_SOURCE_BRAND]?: true;
  /** Message ID owning this source (prevents cross-message highlight/open collisions). */
  messageId?: string;
  /**
   * Resolved 1-based citation index for marker mapping, or `null` for unindexed items
   * in a mixed payload where other items carry explicit `citation_index`.
   */
  index: number | null;
  /** True when `index` came from an explicit `citation_index` field in the payload. */
  hasExplicitIndex?: boolean;
  citation_index?: number | null;
  cited_in_answer?: boolean | null;
  evidence_role?: EvidenceRole | string | null;
  citation: string;
  context_block: string;
  law_title?: string;
  law_document_type?: string;
  law_document_number?: string;
  law_date_enacted?: string;
  law_date_effective?: string;
  law_issuing_authority?: string;
  chapter_number?: string;
  chapter_title?: string;
  article_number?: string;
  article_title?: string;
  clause_number?: string;
  point_number?: string | null;
  /** Legacy scalar score preserved as-is; NEVER multiplied by 100. */
  score?: number | null;
  score_details?: ScoreDetails | null;
  source_provenance?: SourceProvenance | null;
  source_verification?: SourceVerification | null;
  related_amendments?: Array<Record<string, string>>;
  [key: string]: unknown;
}

/**
 * Single citation marker regex matching DATA02C contract:
 *   `\[\s*(\d+)\s*\]|【\s*(\d+)\s*】`
 * Intentionally does NOT match grouped `[1, 2]` or range `[1-3]` markers.
 */
export const CITATION_MARKER_REGEX = /\[\s*(\d+)\s*\]|【\s*(\d+)\s*】/g;

export interface ParsedCitationMarker {
  index: number;
  raw: string;
  start: number;
  end: number;
}

/**
 * Extract valid single citation markers (`[N]` or `【N】`, N >= 1) from text.
 */
export function extractCitationMarkers(text: string): ParsedCitationMarker[] {
  if (!text) return [];
  const results: ParsedCitationMarker[] = [];
  for (const match of text.matchAll(CITATION_MARKER_REGEX)) {
    const digits = match[1] ?? match[2];
    if (!digits) continue;
    const num = Number.parseInt(digits, 10);
    if (!Number.isSafeInteger(num) || num < 1) continue;
    results.push({
      index: num,
      raw: match[0],
      start: match.index ?? 0,
      end: (match.index ?? 0) + match[0].length,
    });
  }
  return results;
}

/**
 * Validate an explicit `citation_index` value (integer >= 1).
 */
export function normalizeCitationIndex(raw: unknown): number | null {
  if (typeof raw === "number" && Number.isInteger(raw) && raw >= 1) {
    return raw;
  }
  return null;
}

function asOptionalString(v: unknown): string | undefined {
  return typeof v === "string" && v.trim().length > 0 ? v.trim() : undefined;
}

function asNullableString(v: unknown): string | null | undefined {
  if (v === null) return null;
  if (typeof v === "string") {
    const t = v.trim();
    return t.length > 0 ? t : null;
  }
  return undefined;
}

function asOptionalBooleanOrNull(v: unknown): boolean | null | undefined {
  if (typeof v === "boolean") return v;
  if (v === null) return null;
  return undefined;
}

function normalizeFiniteNumberOrNull(v: unknown): number | null {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  return null;
}

function normalizeScoreDetails(raw: unknown): ScoreDetails | null | undefined {
  if (raw === undefined) return undefined;
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) return null;
  const obj = raw as Record<string, unknown>;
  return {
    origin: typeof obj.origin === "string" ? obj.origin : null,
    pinecone_similarity: normalizeFiniteNumberOrNull(obj.pinecone_similarity),
    lexical_normalized_hits: normalizeFiniteNumberOrNull(obj.lexical_normalized_hits),
    fusion_score: normalizeFiniteNumberOrNull(obj.fusion_score),
    rerank_score: normalizeFiniteNumberOrNull(obj.rerank_score),
  };
}

function normalizeSourceProvenance(raw: unknown): SourceProvenance | null | undefined {
  if (raw === undefined) return undefined;
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) return null;
  const obj = raw as Record<string, unknown>;
  return {
    ...obj,
    source_version: asNullableString(obj.source_version) ?? null,
    source_json_sha256: asNullableString(obj.source_json_sha256) ?? null,
    source_artifact: asNullableString(obj.source_artifact) ?? null,
    raw_node_id: asNullableString(obj.raw_node_id) ?? null,
    source_doc_sha256: asNullableString(obj.source_doc_sha256) ?? null,
  };
}

function normalizeSourceVerification(raw: unknown): SourceVerification | null | undefined {
  if (raw === undefined) return undefined;
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) return null;
  const obj = raw as Record<string, unknown>;
  return {
    status: typeof obj.status === "string" ? obj.status : null,
    reason: typeof obj.reason === "string" ? obj.reason : null,
  };
}

function isPlainRecord(v: unknown): v is Record<string, unknown> {
  return Boolean(v && typeof v === "object" && !Array.isArray(v));
}

function isNormalizedCitationSource(v: unknown): v is CitationSource {
  return Boolean(
    v &&
      typeof v === "object" &&
      (v as CitationSource)[NORMALIZED_SOURCE_BRAND] === true
  );
}

/**
 * Convert raw backend sources[] of a single assistant message into canonical `CitationSource[]`.
 *
 * Mapping rules (FE06-A / FE06R):
 * 1. If ANY valid entry in `rawSources` carries a valid explicit `citation_index >= 1`:
 *    - Every valid entry with explicit `citation_index` uses that exact value.
 *    - Entries without `citation_index` in a mixed payload receive `index: null`
 *      (never auto-numbered, never trusting raw `index`, avoiding collisions).
 * 2. Only when ALL entries in `rawSources` lack explicit `citation_index` (pure legacy history):
 *    - Fallback strictly to the 1-based position `rawSlot + 1` in the original `rawSources` array.
 *    - NEVER trust raw `obj.index` in place of `citation_index`.
 *    - NEVER shift positions of subsequent valid entries when skipping malformed entries.
 */
export function mapMessageSources(
  rawSources: readonly unknown[] | undefined | null,
  messageId?: string
): CitationSource[] {
  if (!Array.isArray(rawSources) || rawSources.length === 0) return [];

  const anyExplicit = rawSources.some(
    (raw) => isPlainRecord(raw) && normalizeCitationIndex(raw.citation_index) !== null
  );

  const normalized: CitationSource[] = [];

  for (let rawSlot = 0; rawSlot < rawSources.length; rawSlot++) {
    const obj = rawSources[rawSlot];
    if (!isPlainRecord(obj)) {
      // Skip malformed entry WITHOUT shifting 1-based rawSlot positions of subsequent entries.
      continue;
    }

    const explicitIdx = normalizeCitationIndex(obj.citation_index);

    let resolvedIndex: number | null;
    let hasExplicitIndex: boolean;

    if (anyExplicit) {
      resolvedIndex = explicitIdx;
      hasExplicitIndex = explicitIdx !== null;
    } else {
      resolvedIndex = rawSlot + 1;
      hasExplicitIndex = false;
    }

    const rawScore =
      typeof obj.score === "number" && Number.isFinite(obj.score) ? obj.score : null;

    normalized.push({
      [NORMALIZED_SOURCE_BRAND]: true,
      messageId,
      index: resolvedIndex,
      hasExplicitIndex,
      citation_index: explicitIdx,
      cited_in_answer: asOptionalBooleanOrNull(obj.cited_in_answer),
      evidence_role: asNullableString(obj.evidence_role),
      citation: asOptionalString(obj.citation) || asOptionalString(obj.title) || "",
      context_block:
        typeof obj.context_block === "string"
          ? obj.context_block
          : typeof obj.snippet === "string"
            ? obj.snippet
            : "",
      law_title: asOptionalString(obj.law_title),
      law_document_type: asOptionalString(obj.law_document_type),
      law_document_number: asOptionalString(obj.law_document_number),
      law_date_enacted: asOptionalString(obj.law_date_enacted),
      law_date_effective: asOptionalString(obj.law_date_effective),
      law_issuing_authority: asOptionalString(obj.law_issuing_authority),
      chapter_number: asOptionalString(obj.chapter_number),
      chapter_title: asOptionalString(obj.chapter_title),
      article_number: asOptionalString(obj.article_number),
      article_title: asOptionalString(obj.article_title),
      clause_number: asOptionalString(obj.clause_number),
      point_number: asNullableString(obj.point_number),
      score: rawScore,
      score_details: normalizeScoreDetails(obj.score_details),
      source_provenance: normalizeSourceProvenance(obj.source_provenance),
      source_verification: normalizeSourceVerification(obj.source_verification),
      related_amendments: Array.isArray(obj.related_amendments)
        ? (obj.related_amendments as Array<Record<string, string>>)
        : undefined,
    });
  }

  return normalized;
}

/**
 * Build an O(1) lookup map from citation marker index -> `CitationSource`.
 *
 * - If ANY source carries explicit `citation_index >= 1`, ONLY explicit `citation_index`
 *   entries are mapped (never auto-falling back to array position or raw `index`).
 * - Otherwise (legacy payloads without any `citation_index`):
 *   - For normalized `CitationSource` objects produced by `mapMessageSources()`, uses their
 *     preserved non-shifted 1-based `index`.
 *   - For unnormalized raw inputs passed directly, falls back strictly to 1-based slot
 *     position `i + 1` (ignoring raw `index` and never shifting past malformed entries).
 */
export function buildCitationIndexMap(
  sources: readonly CitationSource[]
): Map<number, CitationSource> {
  const map = new Map<number, CitationSource>();
  if (!Array.isArray(sources) || sources.length === 0) return map;

  const anyExplicit = sources.some(
    (s) => isPlainRecord(s) && normalizeCitationIndex(s.citation_index) !== null
  );

  if (anyExplicit) {
    for (const s of sources) {
      if (!isPlainRecord(s)) continue;
      const explicit = normalizeCitationIndex(s.citation_index);
      if (explicit !== null && !map.has(explicit)) {
        map.set(explicit, s as CitationSource);
      }
    }
    return map;
  }

  for (let i = 0; i < sources.length; i++) {
    const s = sources[i];
    if (!isPlainRecord(s)) continue;
    const idx = isNormalizedCitationSource(s)
      ? normalizeCitationIndex(s.index)
      : i + 1;
    if (idx !== null && !map.has(idx)) {
      map.set(idx, s as CitationSource);
    }
  }
  return map;
}

/**
 * Resolve a single marker index against a message's sources[].
 */
export function resolveCitationSource(
  sources: readonly CitationSource[],
  markerIndex: number
): CitationSource | undefined {
  if (!Number.isInteger(markerIndex) || markerIndex < 1) return undefined;
  return buildCitationIndexMap(sources).get(markerIndex);
}

/**
 * Group sources into cited, supplemental (explicitly uncited), and unspecified
 * WITHOUT mutating indices or dropping any source.
 */
export function partitionMessageSources(sources: readonly CitationSource[]): {
  cited: CitationSource[];
  supplemental: CitationSource[];
  unspecified: CitationSource[];
} {
  const cited: CitationSource[] = [];
  const supplemental: CitationSource[] = [];
  const unspecified: CitationSource[] = [];
  for (const s of sources) {
    if (s.cited_in_answer === true) {
      cited.push(s);
    } else if (s.cited_in_answer === false) {
      supplemental.push(s);
    } else {
      unspecified.push(s);
    }
  }
  return { cited, supplemental, unspecified };
}

export interface SourcesSummary {
  label: string;
  citedCount: number;
  uncitedCount: number;
  unknownCount: number;
  totalCount: number;
  showGroups: boolean;
}

/**
 * Compute an honest, semantically accurate summary label for a message's sources:
 * - Only `cited_in_answer === true` is counted as "được trích dẫn".
 * - `cited_in_answer === false` is counted as "không được trích dẫn".
 * - `null`/missing is counted as "chưa xác định" (never counted as cited!).
 * - When all sources have unknown cited status, uses neutral "Nguồn tham khảo".
 */
export function formatSourcesSummary(sources: readonly CitationSource[]): SourcesSummary {
  const { cited, supplemental, unspecified } = partitionMessageSources(sources);
  const citedCount = cited.length;
  const uncitedCount = supplemental.length;
  const unknownCount = unspecified.length;
  const totalCount = sources.length;

  const nonEmptyBuckets =
    (citedCount > 0 ? 1 : 0) + (uncitedCount > 0 ? 1 : 0) + (unknownCount > 0 ? 1 : 0);
  const showGroups = nonEmptyBuckets > 1;

  if (totalCount === 0) {
    return {
      label: "",
      citedCount: 0,
      uncitedCount: 0,
      unknownCount: 0,
      totalCount: 0,
      showGroups: false,
    };
  }

  let label: string;
  if (citedCount > 0 && uncitedCount === 0 && unknownCount === 0) {
    label = `${citedCount} nguồn được trích dẫn`;
  } else if (citedCount === 0 && uncitedCount > 0 && unknownCount === 0) {
    label = `${uncitedCount} nguồn không được trích dẫn`;
  } else if (citedCount === 0 && uncitedCount === 0 && unknownCount > 0) {
    label = `${unknownCount} nguồn tham khảo`;
  } else {
    const parts: string[] = [];
    if (citedCount > 0) parts.push(`${citedCount} được trích dẫn`);
    if (uncitedCount > 0) parts.push(`${uncitedCount} không được trích dẫn`);
    if (unknownCount > 0) parts.push(`${unknownCount} chưa xác định`);
    label = `Nguồn tham khảo: ${parts.join(" · ")}`;
  }

  return {
    label,
    citedCount,
    uncitedCount,
    unknownCount,
    totalCount,
    showGroups,
  };
}

// =========================================================================
// FE06-C — Cited State & Evidence Role (strictly independent)
// =========================================================================

export interface CitedStateDisplay {
  state: "cited" | "uncited" | "unknown";
  label: string;
}

export function formatCitedState(citedInAnswer: boolean | null | undefined): CitedStateDisplay {
  if (citedInAnswer === true) {
    return { state: "cited", label: "Được trích dẫn" };
  }
  if (citedInAnswer === false) {
    return { state: "uncited", label: "Không được trích dẫn" };
  }
  return { state: "unknown", label: "Chưa xác định" };
}

export interface EvidenceRoleDisplay {
  role: "direct" | "supporting" | "unknown";
  label: string;
}

export function formatEvidenceRole(role: string | null | undefined): EvidenceRoleDisplay {
  const norm = typeof role === "string" ? role.trim().toLowerCase() : "";
  if (norm === "direct") {
    return { role: "direct", label: "Nguồn chính" };
  }
  if (norm === "supporting") {
    return { role: "supporting", label: "Nguồn hỗ trợ" };
  }
  return { role: "unknown", label: "Chưa phân loại" };
}

// =========================================================================
// FE06-D — Retrieval Score Semantics (NO percentages, NO progress bars)
// =========================================================================

export interface ScoreBreakdownRow {
  key: "pinecone_similarity" | "lexical_normalized_hits" | "fusion_score" | "rerank_score";
  label: string;
  value: number;
  formatted: string;
}

export interface ScoreDisplay {
  origin: ScoreOrigin | "unknown";
  originLabel: string;
  /** Non-empty status text when no breakdown numbers apply (e.g. graph_expansion unscored / unavailable). */
  statusText: string | null;
  /** Optional semantic note (e.g. parent_projection inheritance caveat). */
  note: string | null;
  rows: ScoreBreakdownRow[];
}

export function isFiniteScoreNumber(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

/**
 * Format a raw retrieval metric cleanly without multiplying by 100 or appending `%`.
 * - Preserves exact `0` (and `-0` as `"0"`).
 * - Preserves very small non-zero numbers (e.g. `0.00001` -> `"1e-5"`, NEVER rounded to `"0"`).
 * - Preserves negative numbers (e.g. rerank `-0.4`) and values `> 1` (e.g. fusion `1.2`).
 */
export function formatRawScoreValue(value: number): string {
  if (!Number.isFinite(value)) return "—";
  if (Object.is(value, -0) || value === 0) return "0";
  const abs = Math.abs(value);
  if (abs < 0.0001) {
    return value.toExponential(4).replace(/\.?0+e/, "e");
  }
  if (abs < 0.01) {
    return value.toFixed(6).replace(/\.?0+$/, "");
  }
  const fixed = value.toFixed(4);
  return fixed.replace(/\.?0+$/, "");
}

export function formatScoreDetails(details: ScoreDetails | null | undefined): ScoreDisplay {
  if (!details || typeof details !== "object") {
    return {
      origin: "unavailable",
      originLabel: "Chưa rõ nguồn điểm",
      statusText: "Chưa rõ nguồn điểm",
      note: null,
      rows: [],
    };
  }

  const rows: ScoreBreakdownRow[] = [];
  const defs: Array<{
    key: ScoreBreakdownRow["key"];
    label: string;
  }> = [
    { key: "pinecone_similarity", label: "Pinecone similarity" },
    { key: "lexical_normalized_hits", label: "Lexical normalized hits" },
    { key: "fusion_score", label: "Fusion score" },
    { key: "rerank_score", label: "Rerank score" },
  ];

  for (const def of defs) {
    const val = details[def.key];
    if (isFiniteScoreNumber(val)) {
      rows.push({
        key: def.key,
        label: def.label,
        value: val,
        formatted: formatRawScoreValue(val),
      });
    }
  }

  const rawOrigin = typeof details.origin === "string" ? details.origin.trim().toLowerCase() : "";

  if (rawOrigin === "retrieval_hit") {
    return {
      origin: "retrieval_hit",
      originLabel: "Truy xuất trực tiếp",
      statusText: rows.length === 0 ? "Chưa có chi tiết điểm" : null,
      note: null,
      rows,
    };
  }

  if (rawOrigin === "parent_projection") {
    return {
      origin: "parent_projection",
      originLabel: "Điểm từ cấp cha",
      statusText: rows.length === 0 ? "Điểm từ cấp cha" : null,
      note: "Điểm được chiếu từ đơn vị cha trong truy xuất, không tính riêng cho điều/khoản/điểm con.",
      rows,
    };
  }

  if (rawOrigin === "graph_expansion") {
    return {
      origin: "graph_expansion",
      originLabel: "Mở rộng đồ thị",
      statusText: rows.length === 0 ? "Chưa được chấm điểm" : null,
      note:
        rows.length === 0
          ? "Nguồn được mở rộng qua quan hệ đồ thị pháp lý nên không có điểm truy xuất riêng."
          : null,
      rows,
    };
  }

  if (rawOrigin === "unavailable" || !rawOrigin) {
    return {
      origin: "unavailable",
      originLabel: "Chưa rõ nguồn điểm",
      statusText: rows.length === 0 ? "Chưa rõ nguồn điểm" : null,
      note: null,
      rows,
    };
  }

  return {
    origin: "unknown",
    originLabel: "Chưa rõ nguồn điểm",
    statusText: rows.length === 0 ? "Chưa rõ nguồn điểm" : null,
    note: null,
    rows,
  };
}

// =========================================================================
// FE06-E — Source Verification & Provenance (independent of B7 answer verification)
// =========================================================================

export interface SourceVerificationDisplay {
  kind: "verified" | "unverified" | "mismatch" | "missing" | "unknown";
  label: string;
  explanation: string;
  reasonLabel: string | null;
  rawReason: string | null;
  isWarning: boolean;
}

const VERIFICATION_REASON_MAP: Record<string, string> = {
  PINNED_ARTIFACT_PATH_AND_PASSAGES: "Đã đối chiếu đường dẫn artifact và đoạn văn bản chuẩn.",
  PINNED_ARTIFACT_UNAVAILABLE: "Chưa có artifact đối chiếu khả dụng cho nguồn này.",
  NO_GRAPH_SOURCE_UNIT: "Nguồn không xuất phát trực tiếp từ đơn vị đồ thị có địa chỉ ổn định.",
  NO_DIRECT_LEGAL_PASSAGE: "Không có đoạn văn bản pháp luật trực tiếp để đối chiếu.",
  INVALID_SOURCE_STRUCTURE: "Cấu trúc artifact nguồn không hợp lệ để đối chiếu.",
};

export function formatSourceVerificationReason(reason: string | null | undefined): string | null {
  if (typeof reason !== "string") return null;
  const trimmed = reason.trim();
  if (!trimmed) return null;
  return VERIFICATION_REASON_MAP[trimmed] ?? `Lý do đối chiếu: ${trimmed}`;
}

/**
 * Format source_verification strictly from `source.source_verification`.
 * NEVER infers VERIFIED from `source_provenance` presence alone.
 */
export function formatSourceVerification(
  verification: SourceVerification | null | undefined
): SourceVerificationDisplay {
  if (!verification || typeof verification !== "object" || !verification.status) {
    return {
      kind: "missing",
      label: "Chưa có thông tin xác minh nguồn",
      explanation: "Bản ghi nguồn này không đi kèm kết quả đối chiếu artifact (ví dụ lịch sử cũ).",
      reasonLabel: null,
      rawReason: null,
      isWarning: false,
    };
  }

  const status = String(verification.status).trim().toUpperCase();
  const rawReason =
    typeof verification.reason === "string" && verification.reason.trim()
      ? verification.reason.trim()
      : null;
  const reasonLabel = formatSourceVerificationReason(rawReason);

  if (status === "VERIFIED") {
    return {
      kind: "verified",
      label: "Đã đối chiếu nguồn",
      explanation:
        "Nội dung nguồn khớp với artifact chuẩn đã xác định. Trạng thái này không khẳng định hiệu lực hiện hành của văn bản hay độ chính xác tuyệt đối của câu trả lời.",
      reasonLabel,
      rawReason,
      isWarning: false,
    };
  }

  if (status === "UNVERIFIED") {
    return {
      kind: "unverified",
      label: "Chưa xác minh nguồn",
      explanation:
        "Nguồn chưa được đối chiếu theo chính sách xác minh artifact hiện hành. Điều này không đồng nghĩa nội dung nguồn là sai.",
      reasonLabel,
      rawReason,
      isWarning: false,
    };
  }

  if (status === "MISMATCH") {
    return {
      kind: "mismatch",
      label: "Nội dung nguồn không khớp dữ liệu",
      explanation:
        "Cảnh báo: Nội dung đoạn nguồn không khớp với artifact đối chiếu đã lưu. Cần kiểm tra lại văn bản gốc.",
      reasonLabel,
      rawReason,
      isWarning: true,
    };
  }

  return {
    kind: "unknown",
    label: "Chưa xác định trạng thái đối chiếu",
    explanation: `Trạng thái đối chiếu chưa được nhận diện (${status}).`,
    reasonLabel,
    rawReason,
    isWarning: false,
  };
}

/**
 * Clean parser display markers like "(implicit)" from chapter title metadata only
 * (never alters `context_block` or canonical provenance fields).
 */
export function cleanChapterTitleDisplay(
  title?: string | null,
  chapterNumber?: string | null
): string | undefined {
  if (typeof title !== "string") return undefined;
  let cleaned = title
    .replace(/\s*\(\s*implicit\s*\)\s*/gi, " ")
    .replace(/\s*\r?\n\s*/g, " — ")
    .replace(/\s{2,}/g, " ")
    .trim();
  if (chapterNumber && cleaned) {
    const escapedNum = chapterNumber.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const prefixRe = new RegExp(`^chương\\s+${escapedNum}(?:\\s*[—:\\-.]\\s*|\\s+|$)`, "iu");
    cleaned = cleaned.replace(prefixRe, "").trim();
  }
  return cleaned || undefined;
}

// =========================================================================
// FE06R — Lossless Legal Context Block Formatting
// =========================================================================

export interface FormattedContextLine {
  kind: "heading" | "clause" | "point" | "metadata" | "paragraph";
  label?: string;
  text: string;
}

export interface FormattedContextBlock {
  notice?: string;
  title?: string;
  content: FormattedContextLine[];
}

const DOCUMENT_TITLE_PATTERN =
  /^(?:Nguồn:\s*)?(?:Bộ luật|Luật|Nghị định|Thông tư|Nghị quyết|Pháp lệnh|Quyết định|Văn bản)(?=[\s:–—-]|$)/iu;

/**
 * Format legal `context_block` for typography without dropping, reordering,
 * or altering legal content or Điều/Khoản/Điểm markers.
 * Invariant: every non-empty line in `context` is preserved verbatim in order
 * (either as `notice`, `title`, or `label + text` within `content`).
 */
export function formatContextBlock(context: string): FormattedContextBlock {
  const lines = (context || "").trim().split(/\r\n?|\n/);
  const notice = lines[0]?.match(/^\[([^[\]]*\p{L}[^[\]]*)\]$/u)?.[1];
  const firstContent = lines.findIndex((line, index) => (!notice || index > 0) && line.trim());
  if (firstContent < 0) return { notice, title: undefined, content: [] };

  const documentName = lines[firstContent].trim();
  const title = DOCUMENT_TITLE_PATTERN.test(documentName) ? documentName : undefined;
  const content: FormattedContextLine[] = [];
  let afterBlank = true;

  for (const rawLine of lines.slice(firstContent + (title ? 1 : 0))) {
    const line = rawLine.trim();
    if (!line) {
      afterBlank = true;
      continue;
    }

    const point = line.match(/^([a-zđ]{1,2}\))(\s*.*)$/iu);
    const article = line.match(/^(Điều\s+\d+[a-z]?(?:[.:]|(?=\s|$)))(.*)$/iu);
    const clause = line.match(
      /^(Khoản\s+\d+[a-z]?(?:,\s*điểm\s+[a-zđ]{1,2})?(?:[.:]|(?=\s|$))|\d+[a-z]?\.(?=\s|$))(.*)$/iu
    );
    if (point) {
      content.push({ kind: "point", label: point[1], text: point[2] });
    } else if (article) {
      content.push({ kind: "heading", label: article[1], text: article[2] });
    } else if (clause) {
      content.push({ kind: "clause", label: clause[1], text: clause[2] });
    } else if (/^(?:Chương\s|Các điểm(?:\s|:)|Quan hệ sửa đổi)/iu.test(line)) {
      content.push({ kind: "heading", text: line });
    } else if (/^(?:Cơ quan ban hành|Ngày ban hành|Ngày có hiệu lực):/iu.test(line)) {
      content.push({ kind: "metadata", text: line });
    } else {
      const previous = content.at(-1);
      const isContinuation =
        previous?.kind === "paragraph" ||
        ((previous?.kind === "point" || previous?.kind === "clause") && /^\s/.test(rawLine));
      if (!afterBlank && previous && isContinuation) previous.text += "\n" + line;
      else content.push({ kind: "paragraph", text: line });
    }
    afterBlank = false;
  }

  return { notice, title, content };
}
