/**
 * Document service - gọi document-service backend.
 */
import { DOCUMENT_GATEWAY_URL, docApi } from "@/lib/services";
import {
  DocumentDetailCache,
  type DocumentFreshnessHint,
  type GetOrFetchOptions,
} from "@/services/documentCache";

export type DocumentType = "ORIGINAL" | "AMENDMENT";
export type ProcessingStatus =
  | "DRAFT"
  | "PROCESSING"
  | "READY"
  | "ACTIVE"
  | "EXPIRED"
  | "FAILED"
  | "AMBIGUOUS"
  /**
   * TASK07G4P1 - demo profile. The document was imported into the serving
   * corpus and passed an APPLICATION-LEVEL read-back verification. This is
   * NOT a production seal: no independent verifier ran, and the document is
   * not published.
   */
  | "DEMO_READY";

export interface DocumentMetadata {
  title: string;
  document_type: DocumentType;
  document_number: string;
  document_year: number;
  status: string;
  date_enacted: string;
  date_effective: string;
  issuing_authority: string;
  source?: string | null;
  version?: string | null;
  /** Optional extended legal metadata (exposed on GET /admin/documents/{doc_id}). */
  legal_type?: string | null;
  signer?: string | null;
  field?: string | null;
  effective_date_notes?: string | null;
  amends_document_id?: string | null;
  amends_revision_id?: string | null;
  target_revisions?: Record<string, string> | null;
}

export interface UploadedFileInfo {
  filename: string;
  supabase_path: string;
  size_bytes: number;
  content_type: string;
  public_url?: string | null;
}

const revisionGateway = DOCUMENT_GATEWAY_URL;

export interface RevisionReceipt {
  document_type: DocumentType;
  doc_id: string;
  revision_id: string;
  operation_id: string;
  status: "REGISTERED" | "QUEUED" | "STAGED" | "INPUT_MISMATCH";
  writer_state: "PENDING" | "STAGING" | "STAGING_FAILED" | "INDEX_STAGED";
  writer_step: string | null;
  search_ready: false;
}

export interface DocumentRecord {
  doc_id: string;
  law_id?: string | null;
  user_id: string;
  document_type: DocumentType;
  status: ProcessingStatus;
  metadata: DocumentMetadata;
  files: UploadedFileInfo[];
  structured_law_path?: string | null;
  structured_relationships_path?: string | null;
  intermediate_json_path?: string | null;
  /** TASK07G4P1 - demo import profile marker. */
  import_profile?: string;
  import_revision_id?: string;
  created_at: string;
  updated_at: string;
}

export interface DocumentListResponse {
  documents: DocumentRecord[];
  total: number;
}

export interface ProcessingLogEntry {
  stage: string;
  status: string; // "started" | "success" | "error" | "warning"
  message: string;
  timestamp: string;
  /** Loại lỗi (vd: "KeyError") — chỉ có khi status là error/warning */
  error_type?: string | null;
  /** Stack trace đầy đủ — chỉ có khi status là error/warning */
  traceback?: string | null;
}

/** Structured legal table (optional, if exposed by Backend). */
export interface LawTable {
  id: string;
  caption?: string;
  headers: string[];
  rows: string[][];
}

/** Point (Điểm a, b, c, đ...) matching document-service/schema/schema.json v1.1.0. */
export interface LawPoint {
  id: string;
  document_id?: string;
  clause_id?: string;
  number: string;
  text: string;
}

/** Clause (Khoản 1, 2, 3...) matching document-service/schema/schema.json v1.1.0. */
export interface LawClause {
  id: string;
  document_id?: string;
  article_id?: string;
  number: string;
  text: string;
  points?: LawPoint[];
  tables?: LawTable[];
}

/** Article (Điều 1, 2, 3...) matching document-service/schema/schema.json v1.1.0. */
export interface LawArticle {
  id: string;
  document_id?: string;
  chapter_id?: string;
  section_id?: string | null;
  number: string;
  title?: string;
  text?: string;
  clauses?: LawClause[];
  tables?: LawTable[];
}

/** Section (Mục 1, 2...) matching document-service/schema/schema.json v1.1.0. */
export interface LawSection {
  id: string;
  document_id?: string;
  chapter_id?: string;
  number: string;
  title?: string;
  articles?: LawArticle[];
}

/** Chapter (Chương I, II...) matching document-service/schema/schema.json v1.1.0. */
export interface LawChapter {
  id: string;
  document_id?: string;
  number: string;
  title?: string;
  sections?: LawSection[];
  articles?: LawArticle[];
}

/** Appendix (Phụ lục, optional). */
export interface LawAppendix {
  id: string;
  number?: string;
  title: string;
  text?: string;
  tables?: LawTable[];
}

/** Canonical document header inside document-service/schema/schema.json v1.1.0. */
export interface CanonicalLawDocument {
  id: string;
  number: string;
  title: string;
  type: string;
  source_file: string;
  status: string;
  date_enacted: string;
  date_effective: string;
  issuing_authority: string;
  part_note?: string;
  effective_date_notes?: string;
  source_version?: string;
}

/**
 * Structured legal content payload.
 * - Canonical parsed fields (`schema.json` v1.1.0): `schema_version`, `document`, `chapters`.
 * - Optional viewer extensions (not required from import pipeline):
 *   `preamble`, `appendices`, `partial`, `partial_notice`, and node-level `tables`.
 */
export interface StructuredLawContent {
  schema_version?: string;
  document?: CanonicalLawDocument;
  chapters: LawChapter[];
  /** Optional viewer extensions (rendered if Backend provides them). */
  partial?: boolean;
  partial_notice?: string;
  preamble?: string;
  appendices?: LawAppendix[];
}

export type LegalHistoryEventType =
  | "ENACTED"
  | "EFFECTIVE"
  | "AMENDED"
  | "SUPPLEMENTED"
  | "REPLACED"
  | "PARTIAL_EXPIRED"
  | "EXPIRED"
  | "REPEALED"
  | "AMENDS"
  | "ADDS"
  | "REPLACES"
  | "REPEALS"
  | string;

/** Legal lifecycle history event (NOT import/pipeline log). */
export interface LegalHistoryEvent {
  id: string;
  event_type: LegalHistoryEventType;
  date?: string | null;
  title?: string;
  description: string;
  related_doc_id?: string | null;
  related_doc_number?: string | null;
  related_doc_title?: string | null;
  source_ref?: string | null;
  target_ref?: string | null;
}

export interface DocumentDetailResponse {
  document: DocumentRecord;
  logs: ProcessingLogEntry[];
  original_download_ids?: (string | null)[];
  /** Structured canonical law content (schema.json v1.1.0), or null when unavailable. */
  content?: StructuredLawContent | null;
  /** Legal lifecycle history events ([] = verified empty relationship artifact, null = unavailable). */
  history?: LegalHistoryEvent[] | null;
}

export type MetadataPatch = Partial<{
  title: string;
  document_number: string;
  document_year: number;
  status: string;
  date_enacted: string;
  date_effective: string;
  issuing_authority: string;
  source: string;
  version: string;
  amends_document_id: string;
}>;

export interface MetadataUpdateResponse {
  doc_id: string;
  document: DocumentRecord;
  message: string;
}

export interface DeleteResponse {
  doc_id: string;
  deleted_files: string[];
  deleted_json_path: string | null;
  message: string;
}

export interface DemoImportReceipt {
  doc_id: string;
  revision_id: string;
  operation_id: string;
  status: "DEMO_READY" | "FAILED" | "PROCESSING";
  demo_ready: boolean;
  steps: Record<string, unknown>;
}

/**
 * TASK07G4P1 - demo import. Writes straight into the serving corpus and
 * verifies by application-level read-back. Disabled server-side unless
 * DEMO_IMPORT_ENABLED=true.
 */
export interface DemoImportErrorDetail {
  code?: string;
  message?: string;
  revision_id?: string;
  doc_id?: string;
}

const documentDetailCache = new DocumentDetailCache<DocumentDetailResponse>();

export function clearDocumentDetailCache(): void {
  documentDetailCache.clear();
}

export function invalidateDocumentDetailCache(doc_id: string): void {
  documentDetailCache.invalidate(doc_id);
}

export const documentService = {
  /**
   * Upload nhiều file + metadata trong 1 request multipart.
   */
  async upload(
    files: File[],
    metadata: Omit<DocumentMetadata, "status"> & { status?: string }
  ): Promise<RevisionReceipt> {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    form.append("metadata_json", JSON.stringify(metadata));

    const { data } = await docApi.post<RevisionReceipt>(
      "/admin/documents/upload",
      form,
      {
        baseURL: revisionGateway,
        headers: { "Content-Type": "multipart/form-data" },
        timeout: 120000, // 2 phút cho upload lớn
      }
    );
    if (data?.doc_id) {
      documentDetailCache.invalidate(data.doc_id);
    }
    return data;
  },

  async recentRevisions(): Promise<RevisionReceipt[]> {
    return (await docApi.get<RevisionReceipt[]>("/admin/revisions", { baseURL: revisionGateway })).data;
  },

  /**
   * TASK07G4P1 - demo import (localhost demo profile).
   *
   * Unlike `upload`, this route performs the whole pipeline synchronously:
   * parse → structured JSON → Neo4j → Pinecone → Supabase → MongoDB →
   * application-level read-back verification → DEMO_READY.
   *
   * The idempotency key makes an exact retry safe.
   */
  async demoImport(
    files: File[],
    metadata: Omit<DocumentMetadata, "status"> & { status?: string },
    idempotencyKey: string
  ): Promise<DemoImportReceipt> {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    form.append("metadata_json", JSON.stringify(metadata));
    const { data } = await docApi.post<DemoImportReceipt>(
      "/admin/documents/demo-import",
      form,
      {
        baseURL: revisionGateway,
        headers: {
          "Content-Type": "multipart/form-data",
          "Idempotency-Key": idempotencyKey,
        },
        timeout: 600000, // 10 phút: parse + embedding + 3 cloud writes
      }
    );
    if (data?.doc_id) {
      documentDetailCache.invalidate(data.doc_id);
    }
    return data;
  },

  async revision(docId: string, revisionId: string, retry = false): Promise<RevisionReceipt> {
    const url = `/admin/documents/${encodeURIComponent(docId)}/revisions/${encodeURIComponent(revisionId)}`;
    const { data } = await docApi.request<RevisionReceipt>({
      baseURL: revisionGateway, url: retry ? url + "/retry" : url, method: retry ? "post" : "get",
    });
    if (retry || data?.writer_state === "INDEX_STAGED" || data?.writer_state === "STAGING_FAILED") {
      documentDetailCache.invalidate(docId);
    }
    return data;
  },

  async list(limit = 100): Promise<DocumentListResponse> {
    const { data } = await docApi.get<DocumentListResponse>(
      `/admin/documents?limit=${limit}`
    );
    if (Array.isArray(data?.documents)) {
      documentDetailCache.reconcileList(data.documents);
    }
    return data;
  },

  getCachedDetail(
    doc_id: string,
    freshnessHint?: DocumentFreshnessHint | null
  ): DocumentDetailResponse | null {
    return documentDetailCache.get(doc_id, freshnessHint);
  },

  invalidateDetailCache(doc_id: string): void {
    documentDetailCache.invalidate(doc_id);
  },

  clearDetailCache(): void {
    documentDetailCache.clear();
  },

  async getOne(
    doc_id: string,
    options?: GetOrFetchOptions
  ): Promise<DocumentDetailResponse> {
    return documentDetailCache.getOrFetch(
      doc_id,
      async () => {
        const { data } = await docApi.get<DocumentDetailResponse>(
          `/admin/documents/${encodeURIComponent(doc_id)}`
        );
        return data;
      },
      options
    );
  },

  async downloadOriginal(docId: string, fileId: string): Promise<void> {
    const { data, headers } = await docApi.get<Blob>(
      `/admin/documents/${encodeURIComponent(docId)}/originals/${encodeURIComponent(fileId)}`,
      {
        baseURL: revisionGateway,
        responseType: "blob",
        withCredentials: false,
      },
    );
    const disposition = headers["content-disposition"];
    const encoded = typeof disposition === "string"
      ? /(?:^|;\s*)filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1]
      : undefined;
    if (!encoded || data.size === 0) {
      throw new Error("Phản hồi tải file không hợp lệ.");
    }
    const filename = decodeURIComponent(encoded);
    if (!filename || /[/\\\u0000-\u001f\u007f]/.test(filename)) {
      throw new Error("Tên file tải xuống không hợp lệ.");
    }
    const url = URL.createObjectURL(data);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    try {
      link.click();
    } finally {
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
  },

  async patchMetadata(
    doc_id: string,
    patch: MetadataPatch
  ): Promise<MetadataUpdateResponse> {
    const { data } = await docApi.patch<MetadataUpdateResponse>(
      `/admin/documents/${doc_id}/metadata`,
      patch
    );
    documentDetailCache.invalidate(doc_id);
    return data;
  },

  async delete(doc_id: string): Promise<DeleteResponse> {
    const { data } = await docApi.delete<DeleteResponse>(
      `/admin/documents/${doc_id}`
    );
    documentDetailCache.invalidate(doc_id);
    return data;
  },

  async reparse(doc_id: string): Promise<RevisionReceipt> {
    const { data } = await docApi.post<RevisionReceipt>(
      `/admin/documents/${encodeURIComponent(doc_id)}/reparse`, null, { baseURL: revisionGateway }
    );
    documentDetailCache.invalidate(doc_id);
    return data;
  },

  async health(): Promise<{ status: string; service: string }> {
    const { data } = await docApi.get("/admin/health");
    return data;
  },
};
