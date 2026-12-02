import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  FileText,
  LogOut,
  Plus,
  RefreshCw,
  Settings,
  ShieldCheck,
  Inbox,
  AlertTriangle,
} from "lucide-react";
import { toast } from "sonner";

import FilterBar from "@/components/FilterBar";
import DocumentListItem from "@/components/DocumentListItem";
import DocumentFormModal from "@/components/DocumentFormModal";
import DocumentDetailViewer from "@/components/DocumentDetailViewer";
import ThemeSelector from "@/components/ThemeSelector";
import VerificationSettingsPanel from "@/components/VerificationSettingsPanel";
import Modal from "@/components/Modal";
import ConfirmModal from "@/components/ConfirmModal";
import LoadingOverlay from "@/components/LoadingOverlay";
import { StatusPill, type StatusFilterValue } from "@/components/StatusBadge";
import {
  documentService,
  type DocumentRecord,
  type LegalHistoryEvent,
  type RevisionReceipt,
  type ProcessingLogEntry,
  type StructuredLawContent,
} from "@/services/documentService";
import {
  classifyAdminApiError,
  type AdminApiErrorInfo,
} from "@/lib/adminSession";
import { useAdminAuth } from "@/store/useAdminAuth";

/**
 * Filter tiếng Việt + gộp hết hiệu lực (một phần / toàn bộ) thành 1 nhóm.
 */
const STATUS_FILTERS: { value: StatusFilterValue; label: string }[] = [
  { value: "ALL",              label: "Tất cả" },
  { value: "PROCESSING",       label: "Đang xử lý" },
  { value: "FAILED",           label: "Thất bại" },
  { value: "READY",            label: "Thành công" },
  { value: "ACTIVE_EFFECTIVE", label: "Còn hiệu lực" },
  { value: "EXPIRED",          label: "Hết hiệu lực" },
];

// Polling interval khi có doc PROCESSING (ms)
const POLL_INTERVAL_MS = 3000;

interface UploadPageProps {
  section?: "documents" | "settings";
}

export default function UploadPage({ section = "documents" }: UploadPageProps) {
  const navigate = useNavigate();
  const signOut = useAdminAuth((s) => s.signOut);

  const [docs, setDocs] = useState<DocumentRecord[]>([]);
  const docsRef = useRef<DocumentRecord[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [docsError, setDocsError] = useState<AdminApiErrorInfo | null>(null);
  const [hasLoadedDocs, setHasLoadedDocs] = useState(false);
  const [revision, setRevision] = useState<RevisionReceipt | null>(null);
  const [recent, setRecent] = useState<RevisionReceipt[]>([]);
  const [revisionError, setRevisionError] = useState("");
  const [refreshingRevision, setRefreshingRevision] = useState(false);
  const revisionId = revision?.revision_id;
  const lawId = revision?.doc_id;
  const pending = revision?.status === "QUEUED" || revision?.writer_state === "STAGING";
  useEffect(() => {
    if (!revisionId || !lawId || !pending) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const receipt = await documentService.revision(lawId!, revisionId!);
        if (!cancelled) {
          setRevision(receipt);
          setRevisionError("");
          timer = setTimeout(refresh, POLL_INTERVAL_MS);
        }
      } catch {
        if (!cancelled) setRevisionError("Chưa đọc được trạng thái. Hãy kiểm tra lại.");
      }
    }
    timer = setTimeout(refresh, POLL_INTERVAL_MS);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [lawId, revisionId, pending]);

  async function refreshRevision(retry: boolean) {
    if (!revision || refreshingRevision) return;
    setRefreshingRevision(true);
    try {
      const updated = await documentService.revision(revision.doc_id, revision.revision_id, retry);
      setRevision(current => current?.revision_id === updated.revision_id ? updated : current);
      setRevisionError("");
      if (retry) toast.info("Đã gửi yêu cầu tiếp tục. Hãy kiểm tra trạng thái revision.");
    } catch {
      setRevisionError("Chưa xác nhận được yêu cầu. Hãy kiểm tra lại trạng thái.");
    } finally {
      setRefreshingRevision(false);
    }
  }

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilterValue>("ALL");

  // Modal & detail viewer state
  const [createOpen, setCreateOpen] = useState(false);
  const [editDoc, setEditDoc] = useState<DocumentRecord | null>(null);
  const [detailDoc, setDetailDoc] = useState<DocumentRecord | null>(null);
  const [detailLogs, setDetailLogs] = useState<ProcessingLogEntry[]>([]);
  const [detailContent, setDetailContent] = useState<StructuredLawContent | null>(null);
  const [detailHistory, setDetailHistory] = useState<LegalHistoryEvent[] | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [originalIds, setOriginalIds] = useState<(string | null)[]>([]);
  const [downloading, setDownloading] = useState<string | null>(null);
  const downloadInFlight = useRef(false);
  const detailSessionIdRef = useRef(0);
  const detailRequestIdRef = useRef(0);

  // Loading overlay (xoá, re-parse, v.v.)
  const [overlay, setOverlay] = useState<{
    open: boolean;
    message: string;
  }>({ open: false, message: "" });

  // Confirm modal (xoá & đăng xuất)
  const [confirmDelete, setConfirmDelete] = useState<DocumentRecord | null>(null);
  const [deleting, setDeleting] = useState(false);
  const deletingRef = useRef(false);
  const [logoutConfirmOpen, setLogoutConfirmOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const signingOutRef = useRef(false);

  // NEW: Modal cảnh báo khi xoá bị block bởi amendment con (409 từ backend)
  // Hiển thị danh sách các văn bản sửa đổi đang tham chiếu tới doc gốc
  const [blockedByChildren, setBlockedByChildren] = useState<{
    docId: string;
    message: string;
    children: { doc_id: string; title: string; status: string }[];
  } | null>(null);

  useEffect(() => {
    if (section !== "documents") return;
    void fetchDocs();
  }, [section]);

  useEffect(() => {
    if (section !== "documents") return;
    let active = true;
    documentService
      .recentRevisions()
      .then((rows) => {
        if (!active) return;
        setRecent(rows);
        setRevision((current) => current ?? rows[0] ?? null);
      })
      .catch((err) => {
        if (!active) return;
        const classified = classifyAdminApiError(
          err,
          "Chưa tải được lịch sử revision."
        );
        if (classified.kind === "unauthorized") return;
        setRevisionError(classified.message);
      });
    return () => {
      active = false;
    };
  }, [section]);

  function applyDocsList(nextDocs: DocumentRecord[]) {
    // Invalidate detail cache for any document whose pipeline status or updated_at changed
    const prevById = new Map(docsRef.current.map((d) => [d.doc_id, d]));
    for (const next of nextDocs) {
      const prev = prevById.get(next.doc_id);
      if (
        prev &&
        (prev.status !== next.status || prev.updated_at !== next.updated_at)
      ) {
        documentService.invalidateDetailCache(next.doc_id);
      }
    }
    docsRef.current = nextDocs;
    setDocs(nextDocs);
  }

  async function fetchDocs() {
    setLoadingDocs(true);
    setDocsError(null);
    try {
      const res = await documentService.list();
      setDocsError(null);
      setHasLoadedDocs(true);
      applyDocsList(res.documents);
    } catch (err) {
      console.error(err);
      const classified = classifyAdminApiError(
        err,
        "Không tải được danh sách văn bản."
      );
      if (classified.kind === "unauthorized") {
        // Centralized 401 handler clears session, cache, notifies once & redirects to /login
        return;
      }
      setDocsError(classified);
      toast.error(classified.message);
    } finally {
      setLoadingDocs(false);
    }
  }

  // Sequential single-flight polling khi có ít nhất 1 doc PROCESSING (không chồng chéo request)
  const hasProcessingDocs = section === "documents" && docs.some((d) => d.status === "PROCESSING");
  useEffect(() => {
    if (!hasProcessingDocs) return;
    let cancelled = false;
    let timer: number | null = null;

    const scheduleNext = () => {
      if (cancelled) return;
      timer = window.setTimeout(pollList, POLL_INTERVAL_MS);
    };

    const pollList = async () => {
      if (cancelled) return;
      try {
        const res = await documentService.list();
        if (cancelled) return;
        applyDocsList(res.documents);
        if (res.documents.some((d) => d.status === "PROCESSING")) {
          scheduleNext();
        }
      } catch (err) {
        console.warn("List poll failed:", err);
        if (!cancelled) {
          scheduleNext();
        }
      }
    };

    scheduleNext();
    return () => {
      cancelled = true;
      if (timer !== null) {
        window.clearTimeout(timer);
      }
    };
  }, [hasProcessingDocs]);

  async function handleSignOut() {
    await signOut();
    navigate("/login", { replace: true });
  }

  async function handleConfirmSignOut() {
    if (signingOutRef.current) return;
    signingOutRef.current = true;
    setSigningOut(true);
    try {
      await handleSignOut();
      setLogoutConfirmOpen(false);
    } finally {
      signingOutRef.current = false;
      setSigningOut(false);
    }
  }

  function closeDetail() {
    detailSessionIdRef.current += 1;
    detailRequestIdRef.current += 1;
    setDetailDoc(null);
    setDetailLogs([]);
    setOriginalIds([]);
    setDetailContent(null);
    setDetailHistory(null);
    setDetailError(null);
    setLoadingDetail(false);
  }

  async function openDetail(
    doc: DocumentRecord,
    opts?: { forceRefresh?: boolean }
  ) {
    const forceRefresh = Boolean(opts?.forceRefresh);
    const sessionId = ++detailSessionIdRef.current;
    const requestId = ++detailRequestIdRef.current;

    // FE08R2-D / FE08R3: Reuse valid in-memory cache synchronously only if it is not older
    // than the document list record's updated_at / status (handles remount after server changes).
    if (!forceRefresh && doc.status !== "PROCESSING") {
      const cached = documentService.getCachedDetail(doc.doc_id, {
        doc_id: doc.doc_id,
        status: doc.status,
        updated_at: doc.updated_at,
      });
      if (cached && cached.document?.doc_id === doc.doc_id) {
        setDetailDoc(cached.document);
        setDetailLogs(cached.logs ?? []);
        setOriginalIds(cached.original_download_ids ?? []);
        setDetailContent(cached.content ?? null);
        setDetailHistory(cached.history ?? null);
        setDetailError(null);
        setLoadingDetail(false);
        return;
      }
    }

    setDetailDoc(doc);
    setDetailLogs([]);
    setOriginalIds([]);
    setDetailContent(null);
    setDetailHistory(null);
    setDetailError(null);
    setLoadingDetail(true);
    try {
      const res = await documentService.getOne(doc.doc_id, {
        forceRefresh,
        bypassCache: doc.status === "PROCESSING",
      });
      if (
        sessionId !== detailSessionIdRef.current ||
        requestId !== detailRequestIdRef.current ||
        res.document?.doc_id !== doc.doc_id
      ) {
        return;
      }
      setDetailDoc(res.document);
      setDetailLogs(res.logs ?? []);
      setOriginalIds(res.original_download_ids ?? []);
      setDetailContent(res.content ?? null);
      setDetailHistory(res.history ?? null);
    } catch (err) {
      if (
        sessionId !== detailSessionIdRef.current ||
        requestId !== detailRequestIdRef.current
      ) {
        return;
      }
      console.error(err);
      const classified = classifyAdminApiError(
        err,
        "Không tải được chi tiết văn bản. Vui lòng thử lại."
      );
      if (classified.kind === "unauthorized") {
        return;
      }
      setDetailError(classified.message);
      toast.error(classified.message);
    } finally {
      if (
        sessionId === detailSessionIdRef.current &&
        requestId === detailRequestIdRef.current
      ) {
        setLoadingDetail(false);
      }
    }
  }

  async function downloadOriginal(docId: string, fileId: string) {
    if (downloadInFlight.current) return;
    downloadInFlight.current = true;
    setDownloading(fileId);
    try {
      await documentService.downloadOriginal(docId, fileId);
      toast.success("Đã gửi file đến trình duyệt.");
    } catch (error) {
      const status = (error as { response?: { status?: number } })?.response?.status;
      if (status === 401) {
        return;
      }
      if (status === 403) {
        toast.error("Bạn không có quyền tải file gốc.");
      } else if (status === 404) {
        toast.error("File gốc không còn khả dụng.");
      } else {
        const classified = classifyAdminApiError(
          error,
          "Không tải được file gốc. Vui lòng thử lại."
        );
        toast.error(classified.message);
      }
    } finally {
      downloadInFlight.current = false;
      setDownloading(null);
    }
  }

  /**
   * Auto-poll detail + logs khi đang mở detail viewer của 1 doc PROCESSING.
   * Sử dụng setTimeout tuần tự (single-flight) để không tạo request chồng chéo
   * và không làm starvation khi response chậm hơn 2s; dừng ngay khi đóng, chuyển doc
   * hoặc doc không còn PROCESSING.
   */
  useEffect(() => {
    if (section !== "documents" || !detailDoc || loadingDetail) return;
    if (detailDoc.status !== "PROCESSING") return;

    let cancelled = false;
    let timer: number | null = null;
    const activeSessionId = detailSessionIdRef.current;
    const activeDocId = detailDoc.doc_id;

    const scheduleNext = () => {
      if (cancelled || activeSessionId !== detailSessionIdRef.current) return;
      timer = window.setTimeout(pollOnce, 2000);
    };

    const pollOnce = async () => {
      if (cancelled || activeSessionId !== detailSessionIdRef.current) return;
      const pollReqId = ++detailRequestIdRef.current;
      try {
        // FE08R2-D: Always bypass cache while polling an actively PROCESSING document
        const res = await documentService.getOne(activeDocId, { bypassCache: true });
        if (
          cancelled ||
          activeSessionId !== detailSessionIdRef.current ||
          pollReqId !== detailRequestIdRef.current ||
          res.document?.doc_id !== activeDocId
        ) {
          return;
        }
        setDetailLogs(res.logs ?? []);
        setDetailDoc(res.document);
        setOriginalIds(res.original_download_ids ?? []);
        setDetailContent(res.content ?? null);
        setDetailHistory(res.history ?? null);
        if (res.document.status === "PROCESSING") {
          scheduleNext();
        }
      } catch (err) {
        // silent — sẽ thử lại ở lần poll tiếp theo
        console.warn("Detail poll failed:", err);
        if (!cancelled && activeSessionId === detailSessionIdRef.current) {
          scheduleNext();
        }
      }
    };

    scheduleNext();

    return () => {
      cancelled = true;
      if (timer !== null) {
        window.clearTimeout(timer);
      }
    };
  }, [section, detailDoc?.doc_id, detailDoc?.status, loadingDetail]);

  function askDelete(doc: DocumentRecord) {
    setConfirmDelete(doc);
  }

  async function confirmDeleteAction() {
    if (!confirmDelete || deletingRef.current) return;
    deletingRef.current = true;
    const target = confirmDelete;
    setDeleting(true);
    setOverlay({ open: true, message: `Đang xoá ${target.doc_id}...` });
    try {
      const res = await documentService.delete(target.doc_id);
      toast.success(
        `Đã xoá ${target.doc_id} (${res.deleted_files.length} file).`
      );
      closeDetail();
      setConfirmDelete(null);
      await fetchDocs();
    } catch (err: unknown) {
      // NEW: 409 Conflict — backend trả detail là object có child_amendments
      const axiosErr = err as {
        response?: {
          status?: number;
          data?: {
            detail?:
              | string
              | {
                  message?: string;
                  doc_id?: string;
                  child_amendments?: {
                    doc_id: string;
                    title: string;
                    status: string;
                  }[];
                  child_count?: number;
                };
          };
        };
      };
      const detail = axiosErr?.response?.data?.detail;
      if (
        axiosErr?.response?.status === 409 &&
        detail &&
        typeof detail === "object" &&
        "child_amendments" in detail
      ) {
        // Mở modal cảnh báo chuyên biệt thay vì toast
        setBlockedByChildren({
          docId: target.doc_id,
          message: detail.message ?? "Văn bản này đang được tham chiếu.",
          children: detail.child_amendments ?? [],
        });
      } else if (axiosErr?.response?.status === 401) {
        return;
      } else {
        const classified = classifyAdminApiError(err, "Xoá văn bản thất bại.");
        toast.error(`Xoá thất bại: ${classified.message}`);
      }
    } finally {
      deletingRef.current = false;
      setDeleting(false);
      setOverlay({ open: false, message: "" });
    }
  }

  async function handleReparse(doc: DocumentRecord) {
    setOverlay({ open: true, message: `Đang re-parse ${doc.doc_id}...` });
    try {
      const res = await documentService.reparse(doc.doc_id);
      setRevision(res);
      setRecent(rows => [res, ...rows.filter(r => r.revision_id !== res.revision_id)].slice(0, 50));
      setRevisionError("");
      toast.info("Đã tiếp nhận yêu cầu xử lý lại.");
      if (detailDoc?.doc_id === doc.doc_id) {
        await openDetail(doc, { forceRefresh: true });
      }
      await fetchDocs();
    } catch (err: unknown) {
      const classified = classifyAdminApiError(err, "Re-parse thất bại.");
      if (classified.kind === "unauthorized") {
        return;
      }
      toast.error(`Re-parse thất bại: ${classified.message}`);
    } finally {
      setOverlay({ open: false, message: "" });
    }
  }

  // Filter + search
  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return docs.filter((d) => {
      if (statusFilter === "EXPIRED") {
        if (
          d.metadata.status !== "partial_expired" &&
          d.metadata.status !== "expired"
        ) {
          return false;
        }
      } else if (statusFilter === "ACTIVE_EFFECTIVE") {
        if (d.metadata.status !== "active") return false;
      } else if (statusFilter === "READY") {
        // FE08R2-G: Group READY and DEMO_READY under "Thành công"
        if (d.status !== "READY" && d.status !== "DEMO_READY") return false;
      } else if (statusFilter !== "ALL") {
        if (d.status !== statusFilter) return false;
      }

      if (!q) return true;
      const m = d.metadata;
      return (
        d.doc_id.toLowerCase().includes(q) ||
        m.title.toLowerCase().includes(q) ||
        m.document_number.toLowerCase().includes(q) ||
        m.issuing_authority.toLowerCase().includes(q)
      );
    });
  }, [docs, search, statusFilter]);

  const statusCounts = useMemo(() => {
    const counts: Record<string, number> = { ALL: docs.length };
    for (const d of docs) {
      const bucket = d.status === "DEMO_READY" ? "READY" : d.status;
      counts[bucket] = (counts[bucket] ?? 0) + 1;
      if (d.metadata.status === "active") {
        counts["ACTIVE_EFFECTIVE"] = (counts["ACTIVE_EFFECTIVE"] ?? 0) + 1;
      }
      if (
        d.metadata.status === "partial_expired" ||
        d.metadata.status === "expired"
      ) {
        counts["EXPIRED"] = (counts["EXPIRED"] ?? 0) + 1;
      }
    }
    return counts;
  }, [docs]);

  return (
    <div className="min-h-screen bg-bgdeep">
      {/* Header */}
      <header className="sticky top-0 z-30 bg-white/80 backdrop-blur border-b border-slate-200">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-3 flex items-center justify-between gap-3 flex-wrap">
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-9 h-9 shrink-0 rounded-lg bg-blue-600 text-white flex items-center justify-center shadow-sm">
              <ShieldCheck className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <h1 className="text-base font-semibold text-slate-900 leading-tight truncate">
                Admin · Trợ lý pháp luật giao thông
              </h1>
            </div>
          </div>

          <div className="flex items-center gap-2 sm:gap-3 flex-wrap">
            <nav aria-label="Điều hướng quản trị" className="flex items-center gap-1">
              <Link
                to="/upload"
                aria-current={section === "documents" ? "page" : undefined}
                className="admin-nav-link"
              >
                <FileText className="w-4 h-4 shrink-0" aria-hidden="true" />
                Văn bản
              </Link>
              <Link
                to="/settings"
                aria-current={section === "settings" ? "page" : undefined}
                className="admin-nav-link"
              >
                <Settings className="w-4 h-4 shrink-0" aria-hidden="true" />
                Cài đặt
              </Link>
            </nav>

            <ThemeSelector variant="compact" />

            <button
              type="button"
              onClick={() => setLogoutConfirmOpen(true)}
              className="inline-flex shrink-0 whitespace-nowrap items-center gap-2 px-3 py-1.5 rounded-lg text-sm text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition"
            >
              <LogOut className="w-4 h-4" />
              Đăng xuất
            </button>
          </div>
        </div>
      </header>

      {section === "settings" ? (
        <main className="max-w-4xl mx-auto px-4 sm:px-6 py-6 sm:py-8 space-y-6">
          <section
            aria-label="Cài đặt giao diện Admin Portal"
            className="settings-card shadow-sm p-5 sm:p-6 space-y-4"
          >
            <h2 className="text-lg font-semibold text-[var(--ink)]">
              Giao diện hiển thị
            </h2>
            <ThemeSelector variant="cards" />
          </section>

          <VerificationSettingsPanel />
        </main>
      ) : detailDoc ? (
        <main className="max-w-7xl mx-auto px-4 sm:px-6 py-6 sm:py-8">
          <DocumentDetailViewer
            doc={detailDoc}
            logs={detailLogs}
            originalIds={originalIds}
            content={detailContent}
            history={detailHistory}
            loading={loadingDetail}
            error={detailError}
            downloading={downloading}
            onBack={closeDetail}
            onRetry={() => void openDetail(detailDoc, { forceRefresh: true })}
            onRefresh={() => void openDetail(detailDoc, { forceRefresh: true })}
            onEdit={(target) => setEditDoc(target)}
            onReparse={(target) => void handleReparse(target)}
            onDelete={(target) => askDelete(target)}
            onDownload={(docId, fileId) => void downloadOriginal(docId, fileId)}
          />
        </main>
      ) : (
      <main className="max-w-6xl mx-auto px-6 py-8 space-y-6">
        {!revision && revisionError && <p role="alert">{revisionError}</p>}
        {revision && (
          <section aria-live="polite" className="rounded-xl border bg-white p-4 space-y-2">
            {recent.length > 1 && <select aria-label="Chọn lần nhập" value={revision.revision_id}
              onChange={event => { setRevision(recent.find(r => r.revision_id === event.target.value) ?? null); setRevisionError(""); }}>
              {recent.map(r => <option key={r.revision_id} value={r.revision_id}>{r.doc_id} · {r.revision_id}</option>)}
            </select>}
            <h3 className="font-semibold">Lần nhập {revision.doc_id}</h3>
            <p>{revision.status === "INPUT_MISMATCH" ? "File gốc không khớp. Cần kiểm tra lại."
              : revision.writer_state === "STAGING_FAILED" ? `Xử lý thất bại ở bước ${revision.writer_step}.`
              : revision.writer_state === "INDEX_STAGED" ? "Đã staging chỉ mục. Chưa công bố cho RAG."
              : revision.writer_state === "STAGING" ? `Đang xử lý: ${revision.writer_step}.`
              : revision.status === "STAGED" ? "Đã xác minh file gốc. Chờ tạo chỉ mục."
              : "Đã nhận file. Chờ xử lý."}</p>
            <p className="text-xs text-slate-500">Revision {revision.revision_id}</p>
            {revisionError && <p role="alert">{revisionError}</p>}
            <button type="button" className="rounded-lg border border-slate-200 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50" disabled={refreshingRevision} onClick={() => void refreshRevision(false)}>
              Kiểm tra trạng thái
            </button>
            {(revision.writer_state === "STAGING_FAILED" || revision.status === "QUEUED" ||
              revision.writer_state === "STAGING" || (revision.status === "STAGED" && revision.writer_state === "PENDING")) && (
              <button type="button" className="ml-3 rounded-lg border border-slate-200 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50" disabled={refreshingRevision} onClick={() => void refreshRevision(true)}>
                Tiếp tục xử lý
              </button>
            )}
          </section>
        )}
        {/* Title + actions */}
        <div className="flex items-center justify-between gap-4 flex-wrap">
          <h2 className="text-2xl font-bold text-slate-900">
            Văn bản pháp luật
          </h2>
          <div className="flex items-center gap-2">
            <button
              onClick={() => void fetchDocs()}
              disabled={loadingDocs}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-200 bg-white text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 transition"
            >
              <RefreshCw
                className={`w-4 h-4 ${loadingDocs ? "animate-spin" : ""}`}
              />
              Refresh
            </button>
            <button
              onClick={() => setCreateOpen(true)}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold shadow-sm transition"
            >
              <Plus className="w-4 h-4" />
              Thêm mới
            </button>
          </div>
        </div>

        {/* Search + filter bar */}
        <div className="space-y-3">
          <FilterBar
            search={search}
            onSearchChange={setSearch}
            searchPlaceholder="Tìm theo tiêu đề, số văn bản, cơ quan ban hành..."
          />

          {/* Status filter pills — tiếng Việt */}
          <div className="flex items-center gap-2 flex-wrap">
            {STATUS_FILTERS.map((f) => (
              <StatusPill
                key={f.value}
                value={f.value}
                active={statusFilter === f.value}
                count={statusCounts[f.value]}
                onClick={() => setStatusFilter(f.value)}
              />
            ))}
          </div>
        </div>

        {/* List */}
        {loadingDocs && docs.length === 0 ? (
          <div className="bg-white border border-slate-200 rounded-xl p-12 text-center">
            <RefreshCw className="w-6 h-6 mx-auto mb-2 animate-spin text-slate-400" />
            <p className="text-sm text-slate-500">Đang tải...</p>
          </div>
        ) : docsError && docs.length === 0 ? (
          <div
            role="alert"
            data-docs-error="true"
            data-error-kind={docsError.kind}
            className="bg-white border border-red-200 rounded-xl p-10 text-center space-y-3"
          >
            <AlertTriangle
              className="w-9 h-9 mx-auto text-red-500"
              aria-hidden="true"
            />
            <div className="space-y-1">
              <p className="text-slate-800 font-semibold">
                {docsError.kind === "forbidden"
                  ? "Không có quyền tải danh sách văn bản"
                  : docsError.kind === "network"
                    ? "Không thể kết nối tới máy chủ"
                    : "Không tải được danh sách văn bản"}
              </p>
              <p className="text-sm text-slate-600 max-w-md mx-auto">
                {docsError.message}
              </p>
            </div>
            <div>
              <button
                type="button"
                onClick={() => void fetchDocs()}
                disabled={loadingDocs}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold disabled:opacity-50 transition"
              >
                <RefreshCw
                  className={`w-4 h-4 ${loadingDocs ? "animate-spin" : ""}`}
                  aria-hidden="true"
                />
                Thử lại
              </button>
            </div>
          </div>
        ) : filtered.length === 0 ? (
          <div className="bg-white border border-dashed border-slate-200 rounded-xl p-12 text-center">
            <Inbox className="w-10 h-10 mx-auto mb-3 text-slate-300" />
            <p className="text-slate-700 font-medium">
              {docs.length === 0 && hasLoadedDocs
                ? "Chưa có văn bản nào."
                : "Không có văn bản nào khớp bộ lọc."}
            </p>
            <p className="text-sm text-slate-500 mt-1">
              {docs.length === 0 && hasLoadedDocs
                ? 'Bấm "Thêm mới" để upload văn bản đầu tiên.'
                : "Thử đổi từ khoá hoặc bộ lọc trạng thái."}
            </p>
            {docs.length === 0 && hasLoadedDocs && (
              <button
                onClick={() => setCreateOpen(true)}
                className="mt-4 inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold transition"
              >
                <Plus className="w-4 h-4" />
                Thêm mới
              </button>
            )}
          </div>
        ) : (
          <div className="space-y-2.5">
            {docsError && (
              <div
                role="alert"
                data-docs-error="true"
                data-error-kind={docsError.kind}
                className="flex items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-700"
              >
                <span>{docsError.message}</span>
                <button
                  type="button"
                  onClick={() => void fetchDocs()}
                  disabled={loadingDocs}
                  className="shrink-0 inline-flex items-center gap-1.5 rounded-md border border-red-200 bg-white px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50 disabled:opacity-50"
                >
                  <RefreshCw
                    className={`w-3.5 h-3.5 ${loadingDocs ? "animate-spin" : ""}`}
                    aria-hidden="true"
                  />
                  Thử lại
                </button>
              </div>
            )}
            {filtered.map((d) => (
              <DocumentListItem
                key={d.doc_id}
                doc={d}
                onClick={() => openDetail(d)}
              />
            ))}
          </div>
        )}

        {/* Footer info */}
        {!loadingDocs && filtered.length > 0 && (
          <p className="text-xs text-slate-500 text-center pt-2">
            Hiển thị {filtered.length} / {docs.length} văn bản
          </p>
        )}
      </main>
      )}

      {/* Create modal — truyền allDocuments để select Document gốc */}
      <DocumentFormModal
        open={createOpen}
        mode="create"
        revisions={recent.map(r => r.revision_id === revision?.revision_id ? revision : r)}
        allDocuments={docs}
        onClose={() => setCreateOpen(false)}
        onSaved={(receipt) => {
          setCreateOpen(false);
          if (receipt) {
            setRevision(receipt);
            setRecent(rows => [receipt, ...rows.filter(r => r.revision_id !== receipt.revision_id)].slice(0, 50));
          }
          setRevisionError("");
          void fetchDocs();
        }}
      />

      {/* Edit modal */}
      <DocumentFormModal
        open={editDoc !== null}
        mode="edit"
        initialDoc={editDoc}
        allDocuments={docs}
        onClose={() => setEditDoc(null)}
        onSaved={() => {
          const edited = editDoc;
          setEditDoc(null);
          void fetchDocs();
          if (edited && detailDoc?.doc_id === edited.doc_id) {
            void openDetail(edited, { forceRefresh: true });
          }
        }}
      />

      {/* Confirm logout modal */}
      <ConfirmModal
        open={logoutConfirmOpen}
        title="Xác nhận đăng xuất"
        message="Bạn có chắc chắn muốn đăng xuất không?"
        cancelText="Hủy"
        confirmText="Đăng xuất"
        loadingText="Đang đăng xuất..."
        tone="default"
        initialFocus="cancel"
        loading={signingOut}
        onConfirm={() => void handleConfirmSignOut()}
        onClose={() => {
          if (!signingOut) setLogoutConfirmOpen(false);
        }}
      />

      {/* Confirm delete modal */}
      <ConfirmModal
        open={confirmDelete !== null}
        title="Xác nhận xoá văn bản"
        tone="destructive"
        confirmText={deleting ? "Đang xoá..." : "Xoá vĩnh viễn"}
        cancelText="Huỷ"
        loading={deleting}
        onConfirm={confirmDeleteAction}
        onClose={() => {
          if (!deleting) setConfirmDelete(null);
        }}
      >
        {confirmDelete && (
          <div className="space-y-2">
            <p>
              Bạn sắp xoá văn bản{" "}
              <span className="font-semibold text-slate-900">
                "{confirmDelete.metadata.title}"
              </span>{" "}
              <span className="font-mono text-xs text-slate-500">
                ({confirmDelete.doc_id})
              </span>
              .
            </p>
            <p className="text-slate-600">
              Hành động này sẽ xoá{" "}
              <span className="font-medium">
                {confirmDelete.files.length} file
              </span>{" "}
              trên Cloud Storage, JSON đã parse, records trong MongoDB, đồ thị
              trong Neo4j và vectors trong Pinecone.
            </p>
            <p className="text-red-600 font-medium">
              Hành động này không thể khôi phục.
            </p>
          </div>
        )}
      </ConfirmModal>

      {/* Loading overlay (xoá, re-parse, v.v.) */}
      <LoadingOverlay open={overlay.open} message={overlay.message} />

      {/* NEW: Modal cảnh báo khi xoá bị block bởi amendment con */}
      <Modal
        open={blockedByChildren !== null}
        onClose={() => setBlockedByChildren(null)}
        title="Không thể xoá văn bản gốc"
        description="Có văn bản sửa đổi đang tham chiếu tới văn bản này."
        maxWidthClass="max-w-lg"
        footer={
          <div className="flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={() => setBlockedByChildren(null)}
              className="px-4 py-2 rounded-lg border border-slate-200 bg-white text-sm font-medium text-slate-700 hover:bg-slate-50 transition"
            >
              Đã hiểu
            </button>
            {blockedByChildren && blockedByChildren.children.length === 1 && (
              <button
                type="button"
                onClick={() => {
                  const child = blockedByChildren.children[0];
                  setBlockedByChildren(null);
                  // Mở Detail modal của amendment con để user xử lý
                  const childDoc = docs.find((d) => d.doc_id === child.doc_id);
                  if (childDoc) {
                    setDetailDoc(childDoc);
                    void openDetail(childDoc);
                  }
                }}
                className="px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold shadow-sm transition"
              >
                Mở văn bản sửa đổi
              </button>
            )}
          </div>
        }
      >
        {blockedByChildren && (
          <div className="space-y-4">
            <div className="flex items-start gap-3 bg-amber-50 border border-amber-200 text-amber-900 rounded-lg px-4 py-3 text-sm">
              <AlertTriangle className="w-5 h-5 shrink-0 mt-0.5" />
              <p className="leading-relaxed">{blockedByChildren.message}</p>
            </div>
            <div>
              <p className="text-xs font-medium text-slate-500 uppercase tracking-wide mb-2">
                Văn bản sửa đổi đang tham chiếu ({blockedByChildren.children.length})
              </p>
              <ul className="space-y-1.5">
                {blockedByChildren.children.map((c) => (
                  <li
                    key={c.doc_id}
                    className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-2.5 flex items-center justify-between gap-3"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="font-mono text-xs text-slate-700 truncate">
                        {c.doc_id}
                      </p>
                      <p className="text-sm text-slate-900 truncate">
                        {c.title || "(không có tiêu đề)"}
                      </p>
                    </div>
                    <span className="shrink-0 text-[10px] uppercase tracking-wide font-semibold px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200">
                      {c.status}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
            <div className="text-xs text-slate-500 bg-slate-50 border border-slate-200 rounded-lg px-3 py-2">
              <p className="font-semibold text-slate-700 mb-1">
                Cách xử lý:
              </p>
              <ol className="list-decimal list-inside space-y-0.5">
                <li>
                  Xoá hết các văn bản sửa đổi ở trên, hoặc
                </li>
                <li>
                  Sửa từng văn bản sửa đổi: đổi <code>Loại văn bản</code> thành{" "}
                  <code>Gốc</code> (nếu còn phù hợp), hoặc chuyển sang tham
                  chiếu văn bản gốc khác.
                </li>
              </ol>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
