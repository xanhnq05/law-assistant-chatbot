/**
 * Document service - gọi document-service backend.
 */
import { docApi } from "@/lib/services";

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
  source?: string;
  version?: string;
  amends_document_id?: string;
  amends_revision_id?: string;
}

export interface UploadedFileInfo {
  filename: string;
  supabase_path: string;
  size_bytes: number;
  content_type: string;
  public_url?: string | null;
}

const revisionGateway = import.meta.env.VITE_DOCUMENT_DOWNLOAD_GATEWAY_URL || "http://localhost:8080";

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
  user_id: string;
  document_type: DocumentType;
  status: ProcessingStatus;
  metadata: DocumentMetadata;
  files: UploadedFileInfo[];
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

export interface DocumentDetailResponse {
  document: DocumentRecord;
  logs: ProcessingLogEntry[];
  original_download_ids?: (string | null)[];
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
    return data;
  },

  async revision(docId: string, revisionId: string, retry = false): Promise<RevisionReceipt> {
    const url = `/admin/documents/${encodeURIComponent(docId)}/revisions/${encodeURIComponent(revisionId)}`;
    const { data } = await docApi.request<RevisionReceipt>({
      baseURL: revisionGateway, url: retry ? url + "/retry" : url, method: retry ? "post" : "get",
    });
    return data;
  },

  async list(limit = 100): Promise<DocumentListResponse> {
    const { data } = await docApi.get<DocumentListResponse>(
      `/admin/documents?limit=${limit}`
    );
    return data;
  },

  async getOne(doc_id: string): Promise<DocumentDetailResponse> {
    const { data } = await docApi.get<DocumentDetailResponse>(
      `/admin/documents/${doc_id}`
    );
    return data;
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
    return data;
  },

  async delete(doc_id: string): Promise<DeleteResponse> {
    const { data } = await docApi.delete<DeleteResponse>(
      `/admin/documents/${doc_id}`
    );
    return data;
  },

  async reparse(doc_id: string): Promise<RevisionReceipt> {
    const { data } = await docApi.post<RevisionReceipt>(
      `/admin/documents/${encodeURIComponent(doc_id)}/reparse`, null, { baseURL: revisionGateway }
    );
    return data;
  },

  async health(): Promise<{ status: string; service: string }> {
    const { data } = await docApi.get("/admin/health");
    return data;
  },
};
