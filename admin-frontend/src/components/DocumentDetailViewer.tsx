import {
  useDeferredValue,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import {
  AlertCircle,
  ArrowLeft,
  BookOpen,
  ChevronDown,
  ChevronRight,
  Clock,
  Download,
  FileText,
  History,
  Info,
  ListTree,
  RefreshCw,
  RotateCw,
  Search,
  Trash2,
  X,
} from "lucide-react";

import ProcessingLogPanel from "@/components/ProcessingLogPanel";
import type {
  DocumentRecord,
  LawAppendix,
  LawArticle,
  LawChapter,
  LawClause,
  LawSection,
  LawTable,
  LegalHistoryEvent,
  ProcessingLogEntry,
  StructuredLawContent,
} from "@/services/documentService";

export type DocumentViewerTab = "toan-van" | "thuoc-tinh" | "lich-su" | "tai-ve";

interface DocumentDetailViewerProps {
  doc: DocumentRecord;
  logs: ProcessingLogEntry[];
  originalIds: (string | null)[];
  content?: StructuredLawContent | null;
  history?: LegalHistoryEvent[] | null;
  loading: boolean;
  error: string | null;
  downloading: string | null;
  onBack: () => void;
  onRetry: () => void;
  onRefresh?: () => void;
  onEdit: (doc: DocumentRecord) => void;
  onReparse: (doc: DocumentRecord) => void;
  onDelete: (doc: DocumentRecord) => void;
  onDownload: (docId: string, fileId: string) => void;
}

interface TocNode {
  id: string;
  anchorId: string;
  kind: "chapter" | "section" | "article" | "clause" | "appendix";
  label: string;
  sublabel?: string;
  children: TocNode[];
}

const TABS: { id: DocumentViewerTab; label: string; icon: typeof BookOpen }[] = [
  { id: "toan-van", label: "Toàn văn", icon: BookOpen },
  { id: "thuoc-tinh", label: "Thuộc tính", icon: Info },
  { id: "lich-su", label: "Lịch sử", icon: History },
  { id: "tai-ve", label: "Tải về", icon: Download },
];

const MISSING_LABEL = "Chưa có dữ liệu";
const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

interface NormalizedTable {
  keyId: string;
  caption?: string;
  headers: string[];
  rows: string[][];
}

interface NormalizedPoint {
  keyId: string;
  rawId: string;
  anchorId: string;
  number: string;
  text: string;
}

interface NormalizedClause {
  keyId: string;
  rawId: string;
  anchorId: string;
  number: string;
  text: string;
  points: NormalizedPoint[];
  tables: NormalizedTable[];
}

interface NormalizedArticle {
  keyId: string;
  rawId: string;
  anchorId: string;
  number: string;
  title: string;
  text: string;
  introText: string;
  clauses: NormalizedClause[];
  tables: NormalizedTable[];
}

interface NormalizedSection {
  keyId: string;
  rawId: string;
  anchorId: string;
  number: string;
  title: string;
  displayTitle: string;
  articles: NormalizedArticle[];
}

type NormalizedChapterChild =
  | { kind: "section"; section: NormalizedSection }
  | { kind: "article"; article: NormalizedArticle };

interface NormalizedChapter {
  keyId: string;
  rawId: string;
  anchorId: string;
  number: string;
  title: string;
  displayTitle: string;
  orderedChildren: NormalizedChapterChild[];
}

interface NormalizedAppendix {
  keyId: string;
  rawId: string;
  anchorId: string;
  number: string;
  title: string;
  text: string;
  tables: NormalizedTable[];
}

interface NormalizedLawContent {
  chapters: NormalizedChapter[];
  appendices: NormalizedAppendix[];
  preamble: string;
  partial: boolean;
  partialNotice: string;
  partNote: string;
  hasContent: boolean;
  isMalformed: boolean;
}

function asSafeString(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return "";
}

function normalizeWhitespace(value: string): string {
  return value.replace(/\s+/g, " ").trim();
}

/**
 * Canonical schema v1.1.0 stores full concatenated clause+point text in `article.text`.
 * When `clauses` are present, suppress exact duplication while preserving any unique
 * lead-in paragraph before the first clause (e.g., D151 Điều 1) or distinct parent text.
 */
function extractArticleIntroText(artText: string, clauses: NormalizedClause[]): string {
  if (!artText || clauses.length === 0) return artText;
  const parts: string[] = [];
  for (const cl of clauses) {
    parts.push(`${cl.number}. ${cl.text}`);
    for (const pt of cl.points) {
      parts.push(`${pt.number}) ${pt.text}`);
    }
  }
  const rebuiltNorm = normalizeWhitespace(parts.join("\n"));
  if (!rebuiltNorm) return artText;
  const origNorm = normalizeWhitespace(artText);
  if (origNorm === rebuiltNorm) {
    return "";
  }
  if (origNorm.endsWith(rebuiltNorm)) {
    const marker = `${clauses[0].number}.`;
    let searchFrom = 0;
    while (searchFrom < artText.length) {
      const idx = artText.indexOf(marker, searchFrom);
      if (idx === -1) break;
      if (normalizeWhitespace(artText.slice(idx)) === rebuiltNorm) {
        return artText.slice(0, idx).trim();
      }
      searchFrom = idx + 1;
    }
  }
  return artText;
}

function stripControlChars(value: string): string {
  let out = "";
  for (let i = 0; i < value.length; i++) {
    const code = value.charCodeAt(i);
    if ((code >= 0x20 && code !== 0x7f) || code === 0x09 || code === 0x0a || code === 0x0d) {
      out += value[i];
    }
  }
  return out;
}

/**
 * Strip technical parser-generated markers such as "(implicit)" and non-printable
 * control characters for clean legal display without mutating canonical source data.
 */
function stripParserDisplayMarkers(value: string): string {
  return stripControlChars(value)
    .replace(/\s*\(\s*implicit\s*\)\s*/gi, " ")
    .replace(/\s{2,}/g, " ")
    .trim();
}

function cleanDisplayNoteText(value: string): string {
  return stripControlChars(value).trim();
}

/**
 * Strip only a redundant leading `"Chương <number>"` / `"Mục <number>"` line when
 * the viewer already renders that heading label right above the title.
 */
function stripRedundantHeadingPrefix(title: string, label: string): string {
  const cleaned = stripParserDisplayMarkers(title);
  if (!cleaned || !label) return cleaned;
  const escaped = label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const stripped = cleaned.replace(new RegExp(`^${escaped}(?:\\s*(?:\\r?\\n|:|-|–|—)\\s*|$)`, "i"), "");
  return stripped.trim();
}

function encodeAnchorSegment(rawId: string): string {
  return rawId.replace(/[^A-Za-z0-9-]/g, (ch) => {
    const hex = (ch.codePointAt(0) ?? 0).toString(16);
    return `_x${hex}_`;
  });
}

function allocateNodeIds(
  rawIdInput: unknown,
  fallbackPrefix: string,
  index: number,
  usedKeys: Set<string>,
  usedAnchors: Set<string>
): { rawId: string; keyId: string; anchorId: string } {
  const raw = asSafeString(rawIdInput).trim();
  const baseRaw = raw || `${fallbackPrefix}_${index + 1}`;

  let keyId = baseRaw;
  let kSuffix = 2;
  while (usedKeys.has(keyId)) {
    keyId = `${baseRaw}__${kSuffix++}`;
  }
  usedKeys.add(keyId);

  const baseAnchor = `law-node-${encodeAnchorSegment(baseRaw)}`;
  let anchorId = baseAnchor;
  let aSuffix = 2;
  while (usedAnchors.has(anchorId)) {
    anchorId = `${baseAnchor}__${aSuffix++}`;
  }
  usedAnchors.add(anchorId);

  return { rawId: baseRaw, keyId, anchorId };
}

function parseArticleSortKey(numberStr: string): number | null {
  const m = /(\d+)(?:\.(\d+))?/.exec(numberStr);
  if (!m) return null;
  const major = Number(m[1]);
  const minor = m[2] ? Number(m[2]) / 1000 : 0;
  return Number.isFinite(major) ? major + minor : null;
}

function orderChapterChildren(
  sections: NormalizedSection[],
  articles: NormalizedArticle[]
): NormalizedChapterChild[] {
  if (sections.length === 0) {
    return articles.map((article) => ({ kind: "article", article }));
  }
  if (articles.length === 0) {
    return sections.map((section) => ({ kind: "section", section }));
  }

  // Both direct chapter articles and sections exist: order by leading article number
  // when parseable so articles before Mục 1 stay before Mục 1 and articles after stay after.
  type Entry = {
    child: NormalizedChapterChild;
    sortKey: number | null;
    originalIndex: number;
  };
  const entries: Entry[] = [];
  let seq = 0;

  for (const article of articles) {
    entries.push({
      child: { kind: "article", article },
      sortKey: parseArticleSortKey(article.number),
      originalIndex: seq++,
    });
  }
  for (const section of sections) {
    const firstArtNum = section.articles[0]?.number ?? "";
    entries.push({
      child: { kind: "section", section },
      sortKey: parseArticleSortKey(firstArtNum),
      originalIndex: seq++,
    });
  }

  entries.sort((a, b) => {
    if (a.sortKey !== null && b.sortKey !== null && a.sortKey !== b.sortKey) {
      return a.sortKey - b.sortKey;
    }
    return a.originalIndex - b.originalIndex;
  });

  return entries.map((e) => e.child);
}

function normalizeTables(rawTables: unknown, prefix: string): NormalizedTable[] {
  if (!Array.isArray(rawTables)) return [];
  const out: NormalizedTable[] = [];
  rawTables.forEach((raw, idx) => {
    if (!raw || typeof raw !== "object") return;
    const t = raw as Partial<LawTable>;
    const headers = Array.isArray(t.headers) ? t.headers.map((h) => asSafeString(h)) : [];
    const rows = Array.isArray(t.rows)
      ? (t.rows as unknown[])
          .filter((r): r is unknown[] => Array.isArray(r))
          .map((r) => r.map((cell) => asSafeString(cell)))
      : [];
    const caption = asSafeString(t.caption).trim() || undefined;
    if (headers.length === 0 && rows.length === 0 && !caption) return;
    const rawId = asSafeString(t.id).trim() || `${prefix}_tbl_${idx + 1}`;
    out.push({ keyId: `${rawId}_${idx}`, caption, headers, rows });
  });
  return out;
}

function normalizeLawContent(raw: unknown): NormalizedLawContent {
  if (raw === null || raw === undefined) {
    return {
      chapters: [],
      appendices: [],
      preamble: "",
      partial: false,
      partialNotice: "",
      partNote: "",
      hasContent: false,
      isMalformed: false,
    };
  }
  if (typeof raw !== "object" || Array.isArray(raw)) {
    return {
      chapters: [],
      appendices: [],
      preamble: "",
      partial: false,
      partialNotice: "",
      partNote: "",
      hasContent: false,
      isMalformed: true,
    };
  }

  const obj = raw as Record<string, unknown>;
  const usedKeys = new Set<string>();
  const usedAnchors = new Set<string>();

  const hasValidChaptersArray = Array.isArray(obj.chapters);
  const hasValidAppendicesArray = obj.appendices === undefined || Array.isArray(obj.appendices);

  const normalizeArticle = (rawArt: unknown, idx: number, prefix: string): NormalizedArticle | null => {
    if (!rawArt || typeof rawArt !== "object" || Array.isArray(rawArt)) return null;
    const a = rawArt as Partial<LawArticle>;
    const ids = allocateNodeIds(a.id, `${prefix}_art`, idx, usedKeys, usedAnchors);
    const clauses: NormalizedClause[] = [];
    if (Array.isArray(a.clauses)) {
      a.clauses.forEach((rawCl, cIdx) => {
        if (!rawCl || typeof rawCl !== "object" || Array.isArray(rawCl)) return;
        const cl = rawCl as Partial<LawClause>;
        const clIds = allocateNodeIds(cl.id, `${ids.keyId}_cl`, cIdx, usedKeys, usedAnchors);
        const points: NormalizedPoint[] = [];
        if (Array.isArray(cl.points)) {
          cl.points.forEach((rawPt, pIdx) => {
            if (!rawPt || typeof rawPt !== "object" || Array.isArray(rawPt)) return;
            const pt = rawPt as { id?: unknown; number?: unknown; text?: unknown };
            const rawPtId = asSafeString(pt.id).trim();
            const ptNumber = asSafeString(pt.number).trim();
            const ptText = asSafeString(pt.text);
            if (!rawPtId && !ptNumber && !ptText) return;
            const ptIds = allocateNodeIds(pt.id, `${clIds.keyId}_pt`, pIdx, usedKeys, usedAnchors);
            points.push({
              ...ptIds,
              number: ptNumber || String(pIdx + 1),
              text: ptText,
            });
          });
        }
        const rawClId = asSafeString(cl.id).trim();
        const clNumber = asSafeString(cl.number).trim();
        const clText = asSafeString(cl.text);
        const clTables = normalizeTables(cl.tables, clIds.keyId);
        if (!rawClId && !clNumber && !clText && points.length === 0 && clTables.length === 0) return;
        clauses.push({
          ...clIds,
          number: clNumber || String(cIdx + 1),
          text: clText,
          points,
          tables: clTables,
        });
      });
    }
    const rawArtId = asSafeString(a.id).trim();
    const artNumber = stripParserDisplayMarkers(asSafeString(a.number));
    const artTitle = stripParserDisplayMarkers(asSafeString(a.title));
    const artText = asSafeString(a.text);
    const artTables = normalizeTables(a.tables, ids.keyId);
    if (!rawArtId && !artNumber && !artTitle && !artText && clauses.length === 0 && artTables.length === 0) {
      return null;
    }
    return {
      ...ids,
      number: artNumber || String(idx + 1),
      title: artTitle,
      text: artText,
      introText: extractArticleIntroText(artText, clauses),
      clauses,
      tables: artTables,
    };
  };

  const chapters: NormalizedChapter[] = [];
  if (hasValidChaptersArray) {
    (obj.chapters as unknown[]).forEach((rawCh, chIdx) => {
      if (!rawCh || typeof rawCh !== "object" || Array.isArray(rawCh)) return;
      const ch = rawCh as Partial<LawChapter>;
      const chIds = allocateNodeIds(ch.id, "ch", chIdx, usedKeys, usedAnchors);

      const sections: NormalizedSection[] = [];
      if (Array.isArray(ch.sections)) {
        ch.sections.forEach((rawSec, sIdx) => {
          if (!rawSec || typeof rawSec !== "object" || Array.isArray(rawSec)) return;
          const sec = rawSec as Partial<LawSection>;
          const secIds = allocateNodeIds(sec.id, `${chIds.keyId}_sec`, sIdx, usedKeys, usedAnchors);
          const secArticles: NormalizedArticle[] = [];
          if (Array.isArray(sec.articles)) {
            sec.articles.forEach((ra, aIdx) => {
              const norm = normalizeArticle(ra, aIdx, secIds.keyId);
              if (norm) secArticles.push(norm);
            });
          }
          const rawSecId = asSafeString(sec.id).trim();
          const secNumber = asSafeString(sec.number).trim();
          const secTitle = asSafeString(sec.title).trim();
          if (!rawSecId && !secNumber && !secTitle && secArticles.length === 0) return;
          const finalSecNumber = secNumber || String(sIdx + 1);
          sections.push({
            ...secIds,
            number: finalSecNumber,
            title: secTitle,
            displayTitle: stripRedundantHeadingPrefix(secTitle, formatSectionLabel(finalSecNumber)),
            articles: secArticles,
          });
        });
      }

      const directArticles: NormalizedArticle[] = [];
      if (Array.isArray(ch.articles)) {
        ch.articles.forEach((ra, aIdx) => {
          const norm = normalizeArticle(ra, aIdx, chIds.keyId);
          if (norm) directArticles.push(norm);
        });
      }

      const rawChId = asSafeString(ch.id).trim();
      const chNumber = asSafeString(ch.number).trim();
      const chTitle = asSafeString(ch.title).trim();
      if (!rawChId && !chNumber && !chTitle && sections.length === 0 && directArticles.length === 0) return;
      const finalChNumber = chNumber || String(chIdx + 1);

      chapters.push({
        ...chIds,
        number: finalChNumber,
        title: chTitle,
        displayTitle: stripRedundantHeadingPrefix(chTitle, formatChapterLabel(finalChNumber)),
        orderedChildren: orderChapterChildren(sections, directArticles),
      });
    });
  }

  const appendices: NormalizedAppendix[] = [];
  if (Array.isArray(obj.appendices)) {
    obj.appendices.forEach((rawApp, appIdx) => {
      if (!rawApp || typeof rawApp !== "object" || Array.isArray(rawApp)) return;
      const app = rawApp as Partial<LawAppendix>;
      const appIds = allocateNodeIds(app.id, "app", appIdx, usedKeys, usedAnchors);
      const appNumber = asSafeString(app.number).trim();
      const appTitle = asSafeString(app.title).trim();
      const appText = asSafeString(app.text);
      const appTables = normalizeTables(app.tables, appIds.keyId);
      if (!appNumber && !appTitle && !appText && appTables.length === 0) return;
      appendices.push({
        ...appIds,
        number: appNumber,
        title: appTitle,
        text: appText,
        tables: appTables,
      });
    });
  }

  const docHeader =
    obj.document && typeof obj.document === "object" && !Array.isArray(obj.document)
      ? (obj.document as Record<string, unknown>)
      : null;

  const preamble = asSafeString(obj.preamble).trim();
  const partial = Boolean(obj.partial);
  const partialNotice = asSafeString(obj.partial_notice).trim();
  const partNote = docHeader ? asSafeString(docHeader.part_note).trim() : "";
  const hasContent = chapters.length > 0 || appendices.length > 0;
  const isMalformed =
    !hasContent &&
    (!hasValidChaptersArray ||
      !hasValidAppendicesArray ||
      (Array.isArray(obj.chapters) && obj.chapters.length > 0));

  return {
    chapters,
    appendices,
    preamble,
    partial,
    partialNotice,
    partNote,
    hasContent,
    isMalformed,
  };
}

function formatDateVi(value?: string | null): string {
  const s = asSafeString(value).trim();
  if (!s) return MISSING_LABEL;
  const iso = /^(\d{4})-(\d{2})-(\d{2})/.exec(s);
  if (iso) return `${iso[3]}/${iso[2]}/${iso[1]}`;
  return s;
}

function effectiveStatusVi(status?: string | null): string {
  const s = asSafeString(status).trim().toLowerCase();
  if (s === "active") return "Còn hiệu lực";
  if (s === "partial_expired") return "Hết hiệu lực một phần";
  if (s === "expired") return "Hết hiệu lực";
  return MISSING_LABEL;
}

function formatBytes(sizeBytes?: number | null): string {
  if (typeof sizeBytes !== "number" || Number.isNaN(sizeBytes) || sizeBytes < 0) {
    return MISSING_LABEL;
  }
  if (sizeBytes < 1024) return `${sizeBytes} B`;
  if (sizeBytes < 1024 * 1024) return `${(sizeBytes / 1024).toFixed(1)} KB`;
  return `${(sizeBytes / 1024 / 1024).toFixed(2)} MB`;
}

function detectFileFormat(filename?: string | null, contentType?: string | null): string {
  const name = asSafeString(filename).trim();
  const extMatch = /\.([A-Za-z0-9]+)$/.exec(name);
  if (extMatch) return extMatch[1].toUpperCase();
  const ct = asSafeString(contentType).toLowerCase();
  if (ct.includes("pdf")) return "PDF";
  if (ct.includes("wordprocessingml")) return "DOCX";
  if (ct.includes("msword")) return "DOC";
  return MISSING_LABEL;
}

function historyEventBadge(eventType?: string | null): { label: string; cls: string } {
  const raw = asSafeString(eventType).trim();
  const key = raw.toUpperCase();
  if (key === "ENACTED") {
    return { label: "Ban hành", cls: "bg-slate-100 text-slate-700 border-slate-200" };
  }
  if (key === "EFFECTIVE") {
    return { label: "Có hiệu lực", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" };
  }
  if (key === "AMENDED") {
    return { label: "Được sửa đổi", cls: "bg-amber-50 text-amber-800 border-amber-200" };
  }
  if (key === "AMENDS") {
    return { label: "Sửa đổi văn bản khác", cls: "bg-amber-50 text-amber-800 border-amber-200" };
  }
  if (key === "SUPPLEMENTED") {
    return { label: "Được bổ sung", cls: "bg-indigo-50 text-indigo-700 border-indigo-200" };
  }
  if (key === "ADDS") {
    return { label: "Bổ sung văn bản khác", cls: "bg-indigo-50 text-indigo-700 border-indigo-200" };
  }
  if (key === "REPLACED") {
    return { label: "Được thay thế", cls: "bg-blue-50 text-blue-700 border-blue-200" };
  }
  if (key === "REPLACES") {
    return { label: "Thay thế văn bản khác", cls: "bg-blue-50 text-blue-700 border-blue-200" };
  }
  if (key === "PARTIAL_EXPIRED") {
    return { label: "Hết hiệu lực một phần", cls: "bg-orange-50 text-orange-800 border-orange-200" };
  }
  if (key === "EXPIRED") {
    return { label: "Hết hiệu lực", cls: "bg-red-50 text-red-700 border-red-200" };
  }
  if (key === "REPEALED") {
    return { label: "Bị bãi bỏ", cls: "bg-rose-50 text-rose-700 border-rose-200" };
  }
  if (key === "REPEALS") {
    return { label: "Bãi bỏ văn bản khác", cls: "bg-rose-50 text-rose-700 border-rose-200" };
  }
  return { label: raw || "Sự kiện pháp lý", cls: "bg-slate-100 text-slate-700 border-slate-200" };
}

function parseSortableTimestamp(dateStr?: string | null): number | null {
  const s = asSafeString(dateStr).trim();
  if (!s) return null;
  const isoDate = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (isoDate) {
    return Date.UTC(Number(isoDate[1]), Number(isoDate[2]) - 1, Number(isoDate[3]));
  }
  const ts = Date.parse(s);
  return Number.isNaN(ts) ? null : ts;
}

function sortHistoryNonMutating(history?: LegalHistoryEvent[] | null): LegalHistoryEvent[] {
  if (!Array.isArray(history) || history.length === 0) return [];
  const indexed = history
    .filter((ev): ev is LegalHistoryEvent => Boolean(ev && typeof ev === "object"))
    .map((ev, idx) => ({
      ev,
      idx,
      ts: parseSortableTimestamp(ev.date),
    }));

  indexed.sort((a, b) => {
    if (a.ts !== null && b.ts !== null && a.ts !== b.ts) return a.ts - b.ts;
    if (a.ts !== null && b.ts === null) return -1;
    if (a.ts === null && b.ts !== null) return 1;
    return a.idx - b.idx;
  });

  return indexed.map((item) => item.ev);
}

function formatChapterLabel(number: string): string {
  const n = number.trim();
  return /^chương\b/i.test(n) ? n : `Chương ${n}`;
}

function formatSectionLabel(number: string): string {
  const n = number.trim();
  return /^mục\b/i.test(n) ? n : `Mục ${n}`;
}

function formatArticleLabel(number: string): string {
  const n = number.trim();
  return /^điều\b/i.test(n) ? n : `Điều ${n}`;
}

function formatClauseLabel(number: string): string {
  const n = number.trim();
  return /^khoản\b/i.test(n) ? n : `Khoản ${n}`;
}

function buildArticleTocNode(art: NormalizedArticle): TocNode {
  // FE08R2-C: TOC hierarchy is Chương → Mục (if any) → Điều → Khoản.
  // Points (Điểm) are intentionally excluded from the TOC while remaining fully rendered in body text.
  const clauseNodes: TocNode[] = art.clauses.map((cl) => ({
    id: cl.keyId,
    anchorId: cl.anchorId,
    kind: "clause",
    label: formatClauseLabel(cl.number),
    sublabel: cl.text ? cl.text.slice(0, 64) + (cl.text.length > 64 ? "…" : "") : undefined,
    children: [],
  }));

  return {
    id: art.keyId,
    anchorId: art.anchorId,
    kind: "article",
    label: formatArticleLabel(art.number),
    sublabel: art.title || undefined,
    children: clauseNodes,
  };
}

function buildTocTree(normalized: NormalizedLawContent): TocNode[] {
  if (!normalized.hasContent) return [];
  const nodes: TocNode[] = [];

  for (const ch of normalized.chapters) {
    const children: TocNode[] = [];
    // Follow exact orderedChildren so TOC order matches rendered document order 100%
    for (const child of ch.orderedChildren) {
      if (child.kind === "section") {
        const sec = child.section;
        children.push({
          id: sec.keyId,
          anchorId: sec.anchorId,
          kind: "section",
          label: formatSectionLabel(sec.number),
          sublabel: sec.displayTitle || undefined,
          children: sec.articles.map(buildArticleTocNode),
        });
      } else {
        children.push(buildArticleTocNode(child.article));
      }
    }

    nodes.push({
      id: ch.keyId,
      anchorId: ch.anchorId,
      kind: "chapter",
      label: formatChapterLabel(ch.number),
      sublabel: ch.displayTitle || undefined,
      children,
    });
  }

  for (const app of normalized.appendices) {
    nodes.push({
      id: app.keyId,
      anchorId: app.anchorId,
      kind: "appendix",
      label: app.number ? `Phụ lục ${app.number}` : "Phụ lục",
      sublabel: app.title || undefined,
      children: [],
    });
  }

  return nodes;
}

function collectDefaultExpandedIds(nodes: TocNode[]): Set<string> {
  const expanded = new Set<string>();
  const walk = (list: TocNode[]) => {
    for (const n of list) {
      if (n.kind === "chapter" || n.kind === "section") {
        expanded.add(n.id);
      }
      if (n.children.length > 0) walk(n.children);
    }
  };
  walk(nodes);
  return expanded;
}

function highlightQuery(text: string, query: string): ReactNode {
  const safeText = asSafeString(text);
  const q = query.trim();
  if (!q || !safeText) return safeText;
  const escaped = q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const parts = safeText.split(new RegExp(`(${escaped})`, "gi"));
  if (parts.length <= 1) return safeText;
  return parts.map((part, idx) =>
    part.toLowerCase() === q.toLowerCase() ? (
      <mark key={idx} className="bg-amber-200/80 text-slate-900 rounded px-0.5">
        {part}
      </mark>
    ) : (
      part
    )
  );
}

function countTextMatches(normalized: NormalizedLawContent, query: string): number {
  const q = query.trim().toLowerCase();
  if (!q || !normalized.hasContent) return 0;
  let total = 0;
  const countIn = (s?: string | null) => {
    if (!s) return;
    const lower = s.toLowerCase();
    let idx = 0;
    while ((idx = lower.indexOf(q, idx)) !== -1) {
      total++;
      idx += q.length;
    }
  };
  const countInTables = (tables: NormalizedTable[]) => {
    for (const t of tables) {
      countIn(t.caption);
      for (const h of t.headers) countIn(h);
      for (const r of t.rows) {
        for (const c of r) countIn(c);
      }
    }
  };
  const countInArticle = (art: NormalizedArticle) => {
    countIn(formatArticleLabel(art.number));
    countIn(art.title);
    countIn(art.introText);
    countInTables(art.tables);
    for (const cl of art.clauses) {
      countIn(cl.text);
      countInTables(cl.tables);
      for (const pt of cl.points) countIn(pt.text);
    }
  };

  countIn(normalized.preamble);
  for (const ch of normalized.chapters) {
    countIn(formatChapterLabel(ch.number));
    countIn(ch.displayTitle);
    for (const child of ch.orderedChildren) {
      if (child.kind === "section") {
        countIn(formatSectionLabel(child.section.number));
        countIn(child.section.displayTitle);
        for (const art of child.section.articles) countInArticle(art);
      } else {
        countInArticle(child.article);
      }
    }
  }
  for (const app of normalized.appendices) {
    countIn(app.title);
    countIn(app.text);
    countInTables(app.tables);
  }
  return total;
}

export default function DocumentDetailViewer({
  doc,
  logs,
  originalIds,
  content,
  history,
  loading,
  error,
  downloading,
  onBack,
  onRetry,
  onRefresh,
  onEdit,
  onReparse,
  onDelete,
  onDownload,
}: DocumentDetailViewerProps) {
  const [activeTab, setActiveTab] = useState<DocumentViewerTab>("toan-van");
  const [tocQuery, setTocQuery] = useState("");
  const deferredQuery = useDeferredValue(tocQuery);
  const [activeNodeId, setActiveNodeId] = useState<string | null>(null);
  const [mobileTocOpen, setMobileTocOpen] = useState(false);
  const [partNoteExpanded, setPartNoteExpanded] = useState(false);
  const [showPipelineLogs, setShowPipelineLogs] = useState(false);

  const viewerRootRef = useRef<HTMLElement | null>(null);
  const stickyHeaderRef = useRef<HTMLDivElement | null>(null);
  const tabRefs = useRef<Partial<Record<DocumentViewerTab, HTMLButtonElement | null>>>({});
  const mobileTocBtnRef = useRef<HTMLButtonElement | null>(null);
  const mobileTocDrawerRef = useRef<HTMLElement | null>(null);
  const mobileTocCloseBtnRef = useRef<HTMLButtonElement | null>(null);
  const mobileTocReturnFocusRef = useRef(true);

  // Measure live navbar height and sticky document header height so sticky offset,
  // independent TOC sticky bounds, and provision scroll-margin-top stay exact across
  // desktop, mobile, and long wrapped titles without overlapping the navbar.
  useEffect(() => {
    const root = viewerRootRef.current;
    if (!root || typeof window === "undefined") return;

    const navbar = document.querySelector<HTMLElement>("header.sticky");

    const syncOffsets = () => {
      const navH = navbar ? Math.ceil(navbar.getBoundingClientRect().height) : 61;
      const stickyH = stickyHeaderRef.current
        ? Math.ceil(stickyHeaderRef.current.getBoundingClientRect().height)
        : 136;
      root.style.setProperty("--doc-navbar-h", `${navH}px`);
      root.style.setProperty("--doc-sticky-h", `${stickyH}px`);
    };

    syncOffsets();

    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(syncOffsets);
      if (navbar) ro.observe(navbar);
      if (stickyHeaderRef.current) ro.observe(stickyHeaderRef.current);
    }
    window.addEventListener("resize", syncOffsets);
    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", syncOffsets);
    };
  }, [activeTab, doc.doc_id, loading, error, showPipelineLogs]);

  const safeMeta = (
    doc.metadata && typeof doc.metadata === "object" ? doc.metadata : {}
  ) as Partial<DocumentRecord["metadata"]>;
  const safeFiles = Array.isArray(doc.files)
    ? doc.files.filter((f): f is NonNullable<typeof f> => Boolean(f && typeof f === "object"))
    : [];
  const safeLogs = Array.isArray(logs) ? logs : [];
  const safeOriginalIds = Array.isArray(originalIds) ? originalIds : [];

  const normalizedContent = useMemo(() => normalizeLawContent(content), [content]);
  const tocTree = useMemo(() => buildTocTree(normalizedContent), [normalizedContent]);
  const sortedHistory = useMemo(() => sortHistoryNonMutating(history), [history]);
  const historyState: "populated" | "empty" | "unavailable" = !Array.isArray(history)
    ? "unavailable"
    : sortedHistory.length > 0
      ? "populated"
      : "empty";
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() =>
    collectDefaultExpandedIds(tocTree)
  );

  // Reset to default tab ("Toàn văn") and fresh TOC state whenever viewing a different document
  useEffect(() => {
    setActiveTab("toan-van");
    setTocQuery("");
    setActiveNodeId(null);
    setMobileTocOpen(false);
    setPartNoteExpanded(false);
    setShowPipelineLogs(false);
  }, [doc.doc_id]);

  // Refresh default expanded chapters/sections when structured content arrives
  useEffect(() => {
    setExpandedIds(collectDefaultExpandedIds(tocTree));
    if (tocTree.length > 0) {
      setActiveNodeId((prev) => prev ?? tocTree[0].id);
    }
  }, [tocTree]);

  // Auto-close mobile TOC drawer when viewport resizes to desktop (>= 1024px)
  useEffect(() => {
    if (!mobileTocOpen || typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia("(min-width: 1024px)");
    const handleResize = (e: MediaQueryListEvent | MediaQueryList) => {
      if (e.matches) {
        mobileTocReturnFocusRef.current = false;
        setMobileTocOpen(false);
      }
    };
    handleResize(mq);
    mq.addEventListener("change", handleResize);
    return () => mq.removeEventListener("change", handleResize);
  }, [mobileTocOpen]);

  // Mobile TOC drawer accessibility: initial focus, Tab focus trap, Escape close, body scroll lock, focus restoration
  useEffect(() => {
    if (!mobileTocOpen) return;
    mobileTocReturnFocusRef.current = true;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const initialTarget =
      mobileTocCloseBtnRef.current ??
      mobileTocDrawerRef.current?.querySelector<HTMLElement>(FOCUSABLE_SELECTOR) ??
      mobileTocDrawerRef.current;
    initialTarget?.focus();

    const handleKeyDown = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setMobileTocOpen(false);
        return;
      }
      if (e.key === "Tab") {
        const drawer = mobileTocDrawerRef.current;
        if (!drawer) return;
        const focusables = Array.from(
          drawer.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
        ).filter((el) => el.offsetParent !== null);

        if (focusables.length === 0) {
          e.preventDefault();
          drawer.focus();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement;

        if (!drawer.contains(active)) {
          e.preventDefault();
          (e.shiftKey ? last : first).focus();
        } else if (e.shiftKey && active === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && active === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown, true);
    return () => {
      window.removeEventListener("keydown", handleKeyDown, true);
      document.body.style.overflow = prevOverflow;
      if (
        mobileTocReturnFocusRef.current &&
        mobileTocBtnRef.current &&
        mobileTocBtnRef.current.isConnected &&
        mobileTocBtnRef.current.offsetParent !== null
      ) {
        mobileTocBtnRef.current.focus();
      }
    };
  }, [mobileTocOpen]);

  const hasStructuredContent = normalizedContent.hasContent;

  const matchCount = useMemo(
    () => countTextMatches(normalizedContent, deferredQuery),
    [normalizedContent, deferredQuery]
  );

  const toggleExpand = (nodeId: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(nodeId)) next.delete(nodeId);
      else next.add(nodeId);
      return next;
    });
  };

  const navigateToNode = (node: TocNode, fromMobileDrawer = false) => {
    setActiveNodeId(node.id);
    if (fromMobileDrawer) {
      mobileTocReturnFocusRef.current = false;
      setMobileTocOpen(false);
    }
    const scrollAndFocus = () => {
      const el = document.getElementById(node.anchorId);
      if (el) {
        const reduced =
          typeof window !== "undefined" &&
          window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        el.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
        if (fromMobileDrawer) {
          el.focus({ preventScroll: true });
        }
      }
    };
    if (fromMobileDrawer) {
      window.requestAnimationFrame(scrollAndFocus);
    } else {
      scrollAndFocus();
    }
  };

  const handleTabKeyDown = (e: KeyboardEvent<HTMLButtonElement>, currentIndex: number) => {
    let nextIdx: number | null = null;
    if (e.key === "ArrowRight") nextIdx = (currentIndex + 1) % TABS.length;
    else if (e.key === "ArrowLeft") nextIdx = (currentIndex - 1 + TABS.length) % TABS.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = TABS.length - 1;

    if (nextIdx !== null) {
      e.preventDefault();
      const targetTab = TABS[nextIdx].id;
      setActiveTab(targetTab);
      tabRefs.current[targetTab]?.focus();
    }
  };

  const isProcessing = doc.status === "PROCESSING";
  const effectiveLabel = effectiveStatusVi(safeMeta.status);
  // Strictly show legal_type only; missing legal_type renders "Chưa có dữ liệu"
  // (never substitute ORIGINAL/AMENDMENT which belongs in system technical metadata).
  const legalTypeLabel = asSafeString(safeMeta.legal_type).trim() || null;
  const cleanedPartNote = useMemo(
    () => cleanDisplayNoteText(normalizedContent.partNote),
    [normalizedContent.partNote]
  );

  const renderTocList = (nodes: TocNode[], depth = 0, fromMobileDrawer = false) => (
    <ul className={depth === 0 ? "space-y-0.5" : "mt-0.5 space-y-0.5 pl-3 border-l border-slate-200/80 ml-2.5"}>
      {nodes.map((node) => {
        const hasChildren = node.children.length > 0;
        const isExpanded = expandedIds.has(node.id);
        const isActive = activeNodeId === node.id;
        return (
          <li key={node.id}>
            <div
              className="doc-viewer-toc-item flex items-start gap-1 px-1.5 py-1 text-xs"
              data-active={isActive ? "true" : "false"}
            >
              {hasChildren ? (
                <button
                  type="button"
                  onClick={() => toggleExpand(node.id)}
                  aria-expanded={isExpanded}
                  aria-label={`${isExpanded ? "Thu gọn" : "Mở rộng"} ${node.label}`}
                  className="mt-0.5 shrink-0 rounded p-0.5 text-slate-500 hover:bg-slate-200/70 hover:text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
                >
                  {isExpanded ? (
                    <ChevronDown className="w-3.5 h-3.5" aria-hidden="true" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5" aria-hidden="true" />
                  )}
                </button>
              ) : (
                <span className="w-4.5 shrink-0" aria-hidden="true" />
              )}
              <button
                type="button"
                onClick={() => navigateToNode(node, fromMobileDrawer)}
                aria-current={isActive ? "location" : undefined}
                data-toc-id={node.id}
                data-toc-kind={node.kind}
                data-anchor-id={node.anchorId}
                className="flex-1 min-w-0 text-left leading-snug rounded px-1 py-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
              >
                <span className="block font-medium break-words">{node.label}</span>
                {node.sublabel && (
                  <span className="block text-[11px] text-slate-500 font-normal line-clamp-2 break-words">
                    {node.sublabel}
                  </span>
                )}
              </button>
            </div>
            {hasChildren && isExpanded && renderTocList(node.children, depth + 1, fromMobileDrawer)}
          </li>
        );
      })}
    </ul>
  );

  const renderLawTable = (table: NormalizedTable) => (
    <div key={table.keyId} className="my-3 space-y-1.5">
      {table.caption && (
        <p className="text-xs font-semibold text-slate-700">{highlightQuery(table.caption, deferredQuery)}</p>
      )}
      <div className="doc-viewer-table-wrap">
        <table className="doc-viewer-table">
          {table.headers.length > 0 && (
            <thead>
              <tr>
                {table.headers.map((h, idx) => (
                  <th key={idx} scope="col">
                    {highlightQuery(h, deferredQuery)}
                  </th>
                ))}
              </tr>
            </thead>
          )}
          <tbody>
            {table.rows.map((row, rIdx) => (
              <tr key={rIdx}>
                {row.map((cell, cIdx) => (
                  <td key={cIdx} className="whitespace-pre-line">
                    {highlightQuery(cell, deferredQuery)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );

  const renderArticle = (art: NormalizedArticle) => {
    const isArticleActive = activeNodeId === art.keyId;
    return (
      <article
        key={art.keyId}
        id={art.anchorId}
        data-provision-id={art.keyId}
        data-provision-kind="article"
        data-active-provision={isArticleActive ? "true" : undefined}
        tabIndex={-1}
        className="doc-viewer-provision pt-4 first:pt-0 border-t border-slate-100 first:border-t-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 rounded"
      >
        <h4 className="doc-viewer-provision-anchor text-base font-bold text-slate-900 leading-snug">
          <span>{highlightQuery(formatArticleLabel(art.number), deferredQuery)}</span>
          {art.title ? (
            <span>. {highlightQuery(art.title, deferredQuery)}</span>
          ) : null}
        </h4>

        {art.introText && (
          <p className="mt-2 whitespace-pre-wrap text-[15px] leading-relaxed text-slate-800">
            {highlightQuery(art.introText, deferredQuery)}
          </p>
        )}

        {art.tables.map(renderLawTable)}

        {art.clauses.length > 0 && (
          <div className="mt-2.5 space-y-2.5">
            {art.clauses.map((cl) => {
              const isClauseActive = activeNodeId === cl.keyId;
              return (
                <div
                  key={cl.keyId}
                  id={cl.anchorId}
                  data-provision-id={cl.keyId}
                  data-provision-kind="clause"
                  data-active-provision={isClauseActive ? "true" : undefined}
                  tabIndex={-1}
                  className="doc-viewer-provision pl-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 rounded"
                >
                  <p className="doc-viewer-provision-anchor whitespace-pre-wrap text-[15px] leading-relaxed text-slate-800">
                    <span className="font-semibold text-slate-900 mr-1.5">
                      {cl.number.replace(/\.$/, "")}.
                    </span>
                    {highlightQuery(cl.text, deferredQuery)}
                  </p>

                  {cl.tables.map(renderLawTable)}

                  {cl.points.length > 0 && (
                    <div className="mt-1.5 space-y-1.5 pl-5">
                      {cl.points.map((pt) => (
                        <div
                          key={pt.keyId}
                          id={pt.anchorId}
                          data-provision-id={pt.keyId}
                          data-provision-kind="point"
                          tabIndex={-1}
                          className="doc-viewer-provision focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 rounded"
                        >
                          <p className="whitespace-pre-wrap text-[14.5px] leading-relaxed text-slate-800">
                            <span className="font-semibold text-slate-900 mr-1.5">
                              {pt.number.replace(/\)$/, "")})
                            </span>
                            {highlightQuery(pt.text, deferredQuery)}
                          </p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </article>
    );
  };

  const renderAppendix = (app: NormalizedAppendix) => {
    const isAppendixActive = activeNodeId === app.keyId;
    return (
      <section
        key={app.keyId}
        id={app.anchorId}
        data-provision-id={app.keyId}
        data-provision-kind="appendix"
        data-active-provision={isAppendixActive ? "true" : undefined}
        tabIndex={-1}
        className="doc-viewer-provision pt-6 border-t-2 border-slate-200 space-y-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 rounded"
      >
        <h3 className="doc-viewer-provision-anchor text-base font-bold uppercase tracking-wide text-slate-900">
          {app.number ? `Phụ lục ${app.number}` : "Phụ lục"}
          {app.title ? ` — ${app.title}` : ""}
        </h3>
        {app.text && (
          <p className="whitespace-pre-wrap text-[15px] leading-relaxed text-slate-800">
            {highlightQuery(app.text, deferredQuery)}
          </p>
        )}
        {app.tables.map(renderLawTable)}
      </section>
    );
  };

  return (
    <section
      ref={viewerRootRef}
      className="space-y-4"
      aria-label="Chi tiết văn bản pháp luật"
    >
      {/* Main Viewer Card */}
      <div className="doc-viewer-shell shadow-sm overflow-x-clip">
        {/* FE10-A: Unified Sticky Header (3-zone true-centered title + actions) + Toolbar (Tabs + Inline Search) */}
        <div
          ref={stickyHeaderRef}
          data-testid="doc-viewer-sticky-header"
          className="doc-viewer-sticky-header"
        >
          {/* Row 1: 3-zone Document Header (no redundant badges) */}
          <div className="doc-viewer-header-row">
            <div className="doc-viewer-header-grid">
              {/* Left zone: Back button */}
              <div className="doc-viewer-header-left">
                <button
                  type="button"
                  onClick={onBack}
                  data-testid="doc-viewer-back-btn"
                  className="inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-xs sm:text-sm font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 transition whitespace-nowrap"
                >
                  <ArrowLeft className="w-4 h-4 shrink-0" aria-hidden="true" />
                  <span className="hidden sm:inline">Quay lại danh sách</span>
                  <span className="sm:hidden">Quay lại</span>
                </button>
              </div>

              {/* Center zone: True-centered document title + legal metadata */}
              <div
                className="doc-viewer-header-center"
                data-testid="doc-viewer-header-center"
              >
                <h2 className="doc-viewer-title">
                  {asSafeString(safeMeta.title).trim() || MISSING_LABEL}
                </h2>
                <p className="doc-viewer-meta">
                  {asSafeString(safeMeta.issuing_authority).trim() || MISSING_LABEL} · Ban hành:{" "}
                  {formatDateVi(safeMeta.date_enacted)} · Hiệu lực:{" "}
                  {formatDateVi(safeMeta.date_effective)}
                </p>
              </div>

              {/* Right zone: Admin action buttons */}
              <div
                className="doc-viewer-header-right"
                data-testid="doc-viewer-header-actions"
              >
                {onRefresh && (
                  <button
                    type="button"
                    onClick={onRefresh}
                    disabled={loading}
                    data-testid="doc-viewer-refresh-btn"
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 disabled:cursor-not-allowed transition whitespace-nowrap"
                    title="Tải lại dữ liệu mới nhất từ máy chủ"
                  >
                    <RefreshCw
                      className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`}
                      aria-hidden="true"
                    />
                    <span className="hidden sm:inline">Tải lại</span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => onEdit(doc)}
                  disabled={isProcessing}
                  className="px-2.5 py-1.5 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold shadow-sm disabled:opacity-50 disabled:cursor-not-allowed transition whitespace-nowrap"
                  title={isProcessing ? "Đang xử lý — không thể chỉnh sửa" : "Chỉnh sửa thông tin văn bản"}
                >
                  Chỉnh sửa
                </button>
                <button
                  type="button"
                  onClick={() => onReparse(doc)}
                  disabled={isProcessing}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 disabled:cursor-not-allowed transition whitespace-nowrap"
                  title="Chạy lại toàn bộ pipeline"
                >
                  <RotateCw className="w-3.5 h-3.5" aria-hidden="true" />
                  <span className="hidden sm:inline">Parse lại</span>
                </button>
                <button
                  type="button"
                  onClick={() => onDelete(doc)}
                  disabled={isProcessing}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-red-200 bg-white text-xs font-medium text-red-600 hover:bg-red-50 disabled:opacity-50 disabled:cursor-not-allowed transition whitespace-nowrap"
                  title={isProcessing ? "Đang xử lý — không thể xoá" : "Xoá vĩnh viễn"}
                >
                  <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                  <span className="hidden sm:inline">Xoá</span>
                </button>
              </div>
            </div>

            {(isProcessing || doc.status === "FAILED") && safeLogs.length > 0 && (
              <div className="pt-2 text-center">
                <button
                  type="button"
                  onClick={() => setShowPipelineLogs((v) => !v)}
                  aria-expanded={showPipelineLogs}
                  className="inline-flex items-center gap-1.5 text-xs font-medium text-blue-600 hover:underline"
                >
                  {showPipelineLogs ? "Ẩn nhật ký xử lý" : "Xem nhật ký xử lý"}
                </button>
                {showPipelineLogs && (
                  <div className="mt-2 text-left">
                    <ProcessingLogPanel
                      logs={safeLogs}
                      live={isProcessing}
                      maxHeightClass="max-h-60"
                    />
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Row 2: WAI-ARIA 4-tab bar + Inline Content Search (only on Toàn văn tab) */}
          <div className="doc-viewer-toolbar-row" data-testid="doc-viewer-toolbar-row">
            <div
              role="tablist"
              aria-label="Nội dung chi tiết văn bản"
              className="doc-viewer-tablist"
            >
              {TABS.map((tab, idx) => {
                const Icon = tab.icon;
                const selected = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    ref={(el) => {
                      tabRefs.current[tab.id] = el;
                    }}
                    id={`doc-tab-${tab.id}`}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    aria-controls={`doc-panel-${tab.id}`}
                    tabIndex={selected ? 0 : -1}
                    onClick={() => setActiveTab(tab.id)}
                    onKeyDown={(e) => handleTabKeyDown(e, idx)}
                    className="doc-viewer-tab"
                  >
                    <Icon className="w-4 h-4 shrink-0" aria-hidden="true" />
                    <span>{tab.label}</span>
                    {tab.id === "tai-ve" && safeFiles.length > 0 && (
                      <span className="ml-0.5 rounded-full bg-slate-200/80 px-1.5 py-0.2 text-[11px] font-semibold text-slate-700">
                        {safeFiles.length}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>

            {activeTab === "toan-van" && hasStructuredContent && !loading && !error && (
              <div className="doc-viewer-search-group" data-testid="doc-viewer-inline-search">
                <button
                  ref={mobileTocBtnRef}
                  type="button"
                  onClick={() => setMobileTocOpen(true)}
                  aria-expanded={mobileTocOpen}
                  aria-controls="mobile-toc-drawer"
                  className="lg:hidden inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white text-xs font-semibold text-slate-700 hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 shrink-0"
                >
                  <ListTree className="w-3.5 h-3.5 text-blue-600" aria-hidden="true" />
                  Mục lục
                </button>

                <div className="relative flex-1 min-w-[160px] lg:w-64">
                  <Search
                    className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400"
                    aria-hidden="true"
                  />
                  <input
                    type="search"
                    value={tocQuery}
                    onChange={(e) => setTocQuery(e.target.value)}
                    placeholder="Tìm kiếm trong nội dung..."
                    aria-label="Tìm kiếm trong nội dung văn bản"
                    className="w-full rounded-lg border border-slate-200 bg-white py-1.5 pl-8 pr-7 text-xs text-slate-900 outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
                  />
                  {tocQuery && (
                    <button
                      type="button"
                      onClick={() => setTocQuery("")}
                      aria-label="Xóa từ khóa tìm kiếm"
                      className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:text-slate-700"
                    >
                      <X className="w-3.5 h-3.5" aria-hidden="true" />
                    </button>
                  )}
                </div>

                {deferredQuery.trim() && (
                  <span
                    className="text-xs text-slate-600 whitespace-nowrap"
                    role="status"
                    aria-live="polite"
                  >
                    {matchCount > 0
                      ? `${matchCount} kết quả`
                      : "Không tìm thấy"}
                  </span>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Shared loading / error states */}
        {loading ? (
          <div className="py-16 px-6 text-center" role="status" aria-live="polite">
            <RefreshCw className="w-6 h-6 mx-auto mb-2.5 animate-spin text-blue-600" />
            <p className="text-sm text-slate-600">Đang tải chi tiết văn bản...</p>
          </div>
        ) : error ? (
          <div className="py-14 px-6 text-center space-y-3" role="alert">
            <AlertCircle className="w-8 h-8 mx-auto text-red-500" aria-hidden="true" />
            <p className="text-sm font-medium text-slate-900">Không thể tải chi tiết văn bản</p>
            <p className="text-xs text-slate-500 max-w-md mx-auto">{error}</p>
            <button
              type="button"
              onClick={onRetry}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold transition"
            >
              <RefreshCw className="w-4 h-4" aria-hidden="true" />
              Thử lại
            </button>
          </div>
        ) : (
          <div
            id={`doc-panel-${activeTab}`}
            role="tabpanel"
            aria-labelledby={`doc-tab-${activeTab}`}
            tabIndex={0}
            className="focus-visible:outline-none"
          >
            {/* ── TAB 1: TOÀN VĂN ───────────────────────────────────────── */}
            {activeTab === "toan-van" && (
              <div>
                {!hasStructuredContent ? (
                  <div className="py-14 px-6 text-center space-y-3">
                    <div className="w-12 h-12 mx-auto rounded-full bg-slate-100 text-slate-400 flex items-center justify-center">
                      {normalizedContent.isMalformed ? (
                        <AlertCircle className="w-6 h-6 text-amber-500" aria-hidden="true" />
                      ) : (
                        <BookOpen className="w-6 h-6" aria-hidden="true" />
                      )}
                    </div>
                    <h3 className="text-base font-semibold text-slate-900">
                      {normalizedContent.isMalformed
                        ? "Dữ liệu nội dung không hợp lệ"
                        : "Chưa có dữ liệu toàn văn"}
                    </h3>
                    <p className="text-sm text-slate-600 max-w-lg mx-auto leading-relaxed">
                      {normalizedContent.isMalformed
                        ? "Dữ liệu cấu trúc văn bản nhận từ máy chủ không đúng định dạng hoặc bị thiếu các phần bắt buộc. Vui lòng kiểm tra tệp gốc hoặc chạy Parse lại."
                        : "API chi tiết văn bản hiện tại chưa cung cấp dữ liệu nội dung phân cấp (Chương/Mục/Điều/Khoản/Điểm) cho văn bản này. Hệ thống không hiển thị các đoạn truy xuất rời rạc thay cho nội dung văn bản."}
                    </p>
                    {safeFiles.length > 0 && (
                      <div className="pt-1">
                        <button
                          type="button"
                          onClick={() => setActiveTab("tai-ve")}
                          className="inline-flex items-center gap-2 px-4 py-2 rounded-lg border border-blue-200 bg-blue-50 text-blue-700 hover:bg-blue-100 text-sm font-medium transition"
                        >
                          <Download className="w-4 h-4" aria-hidden="true" />
                          Xem tệp gốc ở tab Tải về ({safeFiles.length})
                        </button>
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="relative">
                    {/* Partial content notice only when Backend explicitly signals partial=true */}
                    {normalizedContent.partial && (
                      <div
                        role="note"
                        className="mx-4 sm:mx-6 mt-4 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900 flex items-start gap-2.5"
                      >
                        <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-amber-600" aria-hidden="true" />
                        <span>
                          {normalizedContent.partialNotice ||
                            "Nội dung hiển thị là phần đã phân tích theo dữ liệu hiện có từ máy chủ."}
                        </span>
                      </div>
                    )}

                    {/* Mobile TOC Drawer (accessible modal dialog with focus trap + Escape) */}
                    {mobileTocOpen && (
                      <div className="lg:hidden fixed inset-0 z-40 flex">
                        <div
                          className="fixed inset-0 bg-slate-900/40"
                          aria-hidden="true"
                          onClick={() => setMobileTocOpen(false)}
                        />
                        <aside
                          ref={mobileTocDrawerRef}
                          id="mobile-toc-drawer"
                          role="dialog"
                          aria-modal="true"
                          aria-labelledby="mobile-toc-drawer-title"
                          tabIndex={-1}
                          className="relative z-10 w-[85vw] max-w-xs h-full bg-white border-r border-slate-200 shadow-xl flex flex-col outline-none"
                        >
                          <div className="px-4 py-3 border-b border-slate-200 flex items-center justify-between gap-2">
                            <span
                              id="mobile-toc-drawer-title"
                              className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900"
                            >
                              <ListTree className="w-4 h-4 text-blue-600" aria-hidden="true" />
                              Mục lục văn bản
                            </span>
                            <button
                              ref={mobileTocCloseBtnRef}
                              type="button"
                              onClick={() => setMobileTocOpen(false)}
                              aria-label="Đóng mục lục"
                              className="rounded-lg p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
                            >
                              <X className="w-4 h-4" aria-hidden="true" />
                            </button>
                          </div>
                          <nav aria-label="Danh sách mục lục văn bản" className="flex-1 overflow-y-auto p-3">
                            {renderTocList(tocTree, 0, true)}
                          </nav>
                        </aside>
                      </div>
                    )}

                    {/* 2-Column Desktop Layout: Independent Sticky Left TOC + Right Structured Legal Content */}
                    <div className="grid grid-cols-1 lg:grid-cols-[280px_minmax(0,1fr)]">
                      <aside
                        aria-label="Mục lục văn bản"
                        className="doc-viewer-toc-aside hidden lg:flex lg:flex-col border-r border-slate-200 bg-slate-50/50"
                      >
                        <div className="px-4 py-3 border-b border-slate-200/80 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-600">
                          <ListTree className="w-4 h-4 text-blue-600" aria-hidden="true" />
                          Mục lục văn bản
                        </div>
                        <nav className="flex-1 overflow-y-auto p-2.5">
                          {renderTocList(tocTree, 0, false)}
                        </nav>
                      </aside>

                      <div className="min-w-0 pr-4 sm:pr-8 pl-9 sm:pl-11 py-6 doc-viewer-prose space-y-6">
                        {normalizedContent.preamble && (
                          <div className="whitespace-pre-wrap text-sm italic text-slate-700 pb-4 border-b border-slate-200">
                            {highlightQuery(normalizedContent.preamble, deferredQuery)}
                          </div>
                        )}

                        {normalizedContent.chapters.map((ch) => {
                          const isChapterActive = activeNodeId === ch.keyId;
                          return (
                            <section
                              key={ch.keyId}
                              id={ch.anchorId}
                              data-provision-id={ch.keyId}
                              data-provision-kind="chapter"
                              data-active-provision={isChapterActive ? "true" : undefined}
                              tabIndex={-1}
                              className="doc-viewer-provision space-y-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 rounded"
                            >
                              <header className="text-center space-y-1 pb-2 border-b border-slate-200/80">
                                <h3 className="doc-viewer-provision-anchor-centered text-base font-bold uppercase tracking-wide text-slate-900">
                                  {highlightQuery(formatChapterLabel(ch.number), deferredQuery)}
                                </h3>
                                {ch.displayTitle && (
                                  <p className="text-sm font-semibold uppercase whitespace-pre-line text-slate-800">
                                    {highlightQuery(ch.displayTitle, deferredQuery)}
                                  </p>
                                )}
                              </header>

                              {ch.orderedChildren.map((child) =>
                                child.kind === "section" ? (
                                  <section
                                    key={child.section.keyId}
                                    id={child.section.anchorId}
                                    data-provision-id={child.section.keyId}
                                    data-provision-kind="section"
                                    data-active-provision={
                                      activeNodeId === child.section.keyId ? "true" : undefined
                                    }
                                    tabIndex={-1}
                                    className="doc-viewer-provision space-y-4 pt-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 rounded"
                                  >
                                    <div className="text-center space-y-0.5">
                                      <h4 className="doc-viewer-provision-anchor-centered text-sm font-bold text-slate-900">
                                        {highlightQuery(formatSectionLabel(child.section.number), deferredQuery)}
                                      </h4>
                                      {child.section.displayTitle && (
                                        <p className="text-sm font-semibold whitespace-pre-line text-slate-700">
                                          {highlightQuery(child.section.displayTitle, deferredQuery)}
                                        </p>
                                      )}
                                    </div>
                                    <div className="space-y-4">
                                      {child.section.articles.map(renderArticle)}
                                    </div>
                                  </section>
                                ) : (
                                  <div key={child.article.keyId} className="space-y-4">
                                    {renderArticle(child.article)}
                                  </div>
                                )
                              )}
                            </section>
                          );
                        })}

                        {normalizedContent.appendices.map(renderAppendix)}

                        {/* FE08R2-B: Preserve canonical part_note (e.g. Nơi nhận / trailing appendices) in a collapsed expandable area at the bottom so it never pushes down Toàn văn/TOC */}
                        {cleanedPartNote && (
                          <section
                            aria-label="Phần cuối văn bản và ghi chú đính kèm"
                            data-testid="part-note-disclosure"
                            className="pt-4 border-t border-slate-200"
                          >
                            <button
                              type="button"
                              onClick={() => setPartNoteExpanded((v) => !v)}
                              aria-expanded={partNoteExpanded}
                              aria-controls="doc-part-note-body"
                              className="inline-flex items-center gap-2 text-xs font-semibold text-slate-600 hover:text-slate-900 px-3 py-2 rounded-lg border border-slate-200 bg-slate-50 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 transition"
                            >
                              {partNoteExpanded ? (
                                <ChevronDown className="w-4 h-4 shrink-0" aria-hidden="true" />
                              ) : (
                                <ChevronRight className="w-4 h-4 shrink-0" aria-hidden="true" />
                              )}
                              <span>
                                {partNoteExpanded
                                  ? "Thu gọn phần cuối văn bản & ghi chú đính kèm"
                                  : "Xem phần cuối văn bản & ghi chú đính kèm"}
                              </span>
                            </button>
                            {partNoteExpanded && (
                              <div
                                id="doc-part-note-body"
                                className="mt-3 rounded-lg border border-slate-200 bg-slate-50/70 p-4 text-sm whitespace-pre-wrap leading-relaxed text-slate-700 font-sans max-h-[60vh] overflow-y-auto"
                              >
                                {highlightQuery(cleanedPartNote, deferredQuery)}
                              </div>
                            )}
                          </section>
                        )}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* ── TAB 2: THUỘC TÍNH ─────────────────────────────────────── */}
            {activeTab === "thuoc-tinh" && (
              <div className="p-5 sm:p-6 space-y-4">
                {/* FE08R2-H: Legal properties only — no technical/system metadata or pipeline logs */}
                <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-700">
                  Thuộc tính văn bản pháp lý
                </h3>
                <div className="doc-viewer-table-wrap">
                  <table className="doc-viewer-table">
                    <tbody>
                      <MetadataRow label="Số ký hiệu" value={safeMeta.document_number} />
                      <MetadataRow label="Tên văn bản" value={safeMeta.title} />
                      <MetadataRow label="Loại văn bản pháp lý" value={legalTypeLabel} />
                      <MetadataRow label="Cơ quan ban hành" value={safeMeta.issuing_authority} />
                      <MetadataRow label="Người ký" value={safeMeta.signer} />
                      <MetadataRow
                        label="Ngày ban hành"
                        value={formatDateVi(safeMeta.date_enacted)}
                      />
                      <MetadataRow
                        label="Ngày hiệu lực"
                        value={formatDateVi(safeMeta.date_effective)}
                      />
                      <MetadataRow label="Tình trạng hiệu lực" value={effectiveLabel} />
                      <MetadataRow label="Lĩnh vực" value={safeMeta.field} />
                      <MetadataRow label="Nguồn văn bản" value={safeMeta.source} />
                      {asSafeString(safeMeta.effective_date_notes).trim() && (
                        <MetadataRow
                          label="Ghi chú hiệu lực"
                          value={safeMeta.effective_date_notes}
                        />
                      )}
                      {asSafeString(safeMeta.amends_document_id).trim() && (
                        <MetadataRow
                          label="Văn bản được sửa đổi"
                          value={safeMeta.amends_document_id}
                        />
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {/* ── TAB 3: LỊCH SỬ ────────────────────────────────────────── */}
            {activeTab === "lich-su" && (
              <div className="p-5 sm:p-6" data-history-state={historyState}>
                {historyState === "populated" ? (
                  <div className="space-y-4">
                    <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-700">
                      Lịch sử hiệu lực văn bản
                    </h3>
                    <ol className="relative border-l-2 border-slate-200 ml-3 space-y-5">
                      {sortedHistory.map((ev, evIdx) => {
                        const badge = historyEventBadge(ev.event_type);
                        const itemKey = asSafeString(ev.id).trim() || `history-${evIdx}`;
                        const relatedLabel =
                          asSafeString(ev.related_doc_number).trim() ||
                          asSafeString(ev.related_doc_id).trim();
                        const relatedTitle = asSafeString(ev.related_doc_title).trim();
                        return (
                          <li key={itemKey} data-history-id={itemKey} className="pl-5 relative">
                            <span
                              className="w-2.5 h-2.5 rounded-full bg-blue-600 ring-4 ring-white absolute -left-[6px] top-1.5"
                              aria-hidden="true"
                            />
                            <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-1.5">
                              <div className="flex items-center gap-2 flex-wrap">
                                <span
                                  className={`inline-flex items-center px-2 py-0.5 rounded-md border text-xs font-semibold ${badge.cls}`}
                                >
                                  {badge.label}
                                </span>
                                <span className="inline-flex items-center gap-1 text-xs font-medium text-slate-500">
                                  <Clock className="w-3.5 h-3.5" aria-hidden="true" />
                                  {formatDateVi(ev.date)}
                                </span>
                              </div>
                              {asSafeString(ev.title).trim() && (
                                <p className="text-sm font-semibold text-slate-900">
                                  {ev.title}
                                </p>
                              )}
                              {asSafeString(ev.description).trim() && (
                                <p className="text-sm text-slate-700 leading-relaxed">
                                  {ev.description}
                                </p>
                              )}
                              {(relatedLabel || relatedTitle || ev.source_ref || ev.target_ref) && (
                                <p className="text-xs text-slate-500 pt-1">
                                  {relatedLabel && (
                                    <span className="font-mono font-medium text-slate-700 mr-1.5">
                                      {relatedLabel}
                                    </span>
                                  )}
                                  {relatedTitle && <span>{relatedTitle}</span>}
                                  {(ev.source_ref || ev.target_ref) && (
                                    <span className="block font-mono text-[11px] text-slate-500 mt-0.5">
                                      {ev.source_ref || ""}
                                      {ev.source_ref && ev.target_ref ? " → " : ""}
                                      {ev.target_ref || ""}
                                    </span>
                                  )}
                                </p>
                              )}
                            </div>
                          </li>
                        );
                      })}
                    </ol>
                  </div>
                ) : (
                  <div className="py-12 text-center space-y-2.5">
                    <div className="w-12 h-12 mx-auto rounded-full bg-slate-100 text-slate-400 flex items-center justify-center">
                      <History className="w-6 h-6" aria-hidden="true" />
                    </div>
                    <h3 className="text-base font-semibold text-slate-900">
                      Chưa có dữ liệu lịch sử pháp lý.
                    </h3>
                    <p className="text-sm text-slate-600 max-w-md mx-auto leading-relaxed">
                      {historyState === "empty"
                        ? "Văn bản này hiện chưa ghi nhận sự kiện sửa đổi, bổ sung, thay thế hoặc bãi bỏ nào."
                        : "Chưa có dữ liệu quan hệ pháp lý cho văn bản này."}
                    </p>
                  </div>
                )}
              </div>
            )}

            {/* ── TAB 4: TẢI VỀ ─────────────────────────────────────────── */}
            {activeTab === "tai-ve" && (
              <div className="p-5 sm:p-6 space-y-4">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-700">
                    Tệp văn bản khả dụng ({safeFiles.length})
                  </h3>
                </div>

                {safeFiles.length === 0 ? (
                  <div className="py-12 text-center border border-dashed border-slate-200 rounded-xl space-y-2">
                    <FileText className="w-8 h-8 mx-auto text-slate-300" aria-hidden="true" />
                    <p className="text-sm font-medium text-slate-700">
                      Chưa có tệp tải về khả dụng.
                    </p>
                  </div>
                ) : (
                  <div className="doc-viewer-table-wrap">
                    <table className="doc-viewer-table">
                      <thead>
                        <tr>
                          <th scope="col">Tên tệp</th>
                          <th scope="col">Định dạng</th>
                          <th scope="col">Dung lượng</th>
                          <th scope="col" className="text-right">Thao tác</th>
                        </tr>
                      </thead>
                      <tbody>
                        {safeFiles.map((f, index) => {
                          const fileId = safeOriginalIds[index] ?? null;
                          const isDownloadingThis = fileId !== null && downloading === fileId;
                          return (
                            <tr key={f.supabase_path || `${f.filename}-${index}`}>
                              <td className="font-medium text-slate-900 break-all">
                                <span className="inline-flex items-center gap-2">
                                  <FileText className="w-4 h-4 shrink-0 text-blue-600" aria-hidden="true" />
                                  <span>{f.filename || MISSING_LABEL}</span>
                                </span>
                              </td>
                              <td>
                                <span className="inline-flex items-center px-2 py-0.5 rounded bg-slate-100 text-slate-700 font-mono text-xs font-medium">
                                  {detectFileFormat(f.filename, f.content_type)}
                                </span>
                              </td>
                              <td className="text-slate-600 whitespace-nowrap">
                                {formatBytes(f.size_bytes)}
                              </td>
                              <td className="text-right whitespace-nowrap">
                                {fileId ? (
                                  <button
                                    type="button"
                                    disabled={downloading !== null}
                                    onClick={() => onDownload(doc.doc_id, fileId)}
                                    aria-label={`${isDownloadingThis ? "Đang tải" : "Tải về"} ${f.filename}`}
                                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold shadow-sm disabled:opacity-50 disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 transition"
                                  >
                                    {isDownloadingThis ? (
                                      <RefreshCw className="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                                    ) : (
                                      <Download className="w-3.5 h-3.5" aria-hidden="true" />
                                    )}
                                    {isDownloadingThis ? "Đang tải..." : "Tải về"}
                                  </button>
                                ) : (
                                  <span className="text-xs italic text-slate-400">
                                    Không khả dụng
                                  </span>
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

function MetadataRow({
  label,
  value,
  mono = false,
}: {
  label: string;
  value?: string | null;
  mono?: boolean;
}) {
  const safeVal = asSafeString(value).trim();
  const hasValue = Boolean(safeVal && safeVal !== MISSING_LABEL);
  return (
    <tr>
      <th scope="row" className="w-[34%] sm:w-[28%] font-medium text-slate-600 bg-slate-50/80">
        {label}
      </th>
      <td
        className={
          hasValue
            ? `text-slate-900 break-words ${mono ? "font-mono text-xs" : ""}`
            : "text-slate-400 italic"
        }
      >
        {hasValue ? safeVal : MISSING_LABEL}
      </td>
    </tr>
  );
}
