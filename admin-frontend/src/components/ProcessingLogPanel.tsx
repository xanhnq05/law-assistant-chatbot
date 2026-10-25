import { useEffect, useRef, useState } from "react";
import { AlertTriangle, ChevronDown, ChevronRight, Copy, Check, Terminal } from "lucide-react";
import { cn } from "@/lib/utils";
import type { ProcessingLogEntry } from "@/services/documentService";

/**
 * Stage tiếng Việt cho processing logs (dễ đọc hơn so với key snake_case).
 */
const STAGE_LABEL_VI: Record<string, string> = {
  list_originals: "Lấy DS file",
  download: "Tải file",
  extract: "Trích xuất",
  parse: "Phân tích cấu trúc",
  validate: "Kiểm tra schema",
  save: "Lưu JSON",
  neo4j_import: "Import Neo4j",
  neo4j_rels_import: "Import quan hệ Neo4j",
  pinecone_import: "Import Pinecone",
  amendment_detect: "Phát hiện sửa đổi",
  complete: "Hoàn tất",
  pipeline: "Pipeline",
  reparse: "Parse lại",
};

/**
 * Màu theo trạng thái log.
 */
const STATUS_STYLE: Record<
  string,
  { text: string; dot: string; badge: string; label: string }
> = {
  success: {
    text: "text-emerald-400",
    dot: "bg-emerald-400",
    badge: "bg-emerald-500/10 text-emerald-300 border-emerald-500/30",
    label: "OK",
  },
  error: {
    text: "text-red-400",
    dot: "bg-red-400",
    badge: "bg-red-500/10 text-red-300 border-red-500/30",
    label: "LỖI",
  },
  warning: {
    text: "text-amber-400",
    dot: "bg-amber-400",
    badge: "bg-amber-500/10 text-amber-300 border-amber-500/30",
    label: "CẢNH BÁO",
  },
  started: {
    text: "text-blue-400",
    dot: "bg-blue-400",
    badge: "bg-blue-500/10 text-blue-300 border-blue-500/30",
    label: "ĐANG CHẠY",
  },
};

function styleFor(status: string) {
  return (
    STATUS_STYLE[status] ?? {
      text: "text-slate-400",
      dot: "bg-slate-400",
      badge: "bg-slate-500/10 text-slate-300 border-slate-500/30",
      label: status.toUpperCase() || "—",
    }
  );
}

/**
 * 1 dòng log có thể mở rộng để xem stack trace.
 */
function LogRow({
  entry,
  defaultOpen,
}: {
  entry: ProcessingLogEntry;
  defaultOpen: boolean;
}) {
  const [expanded, setExpanded] = useState(defaultOpen);
  const [copied, setCopied] = useState(false);
  const style = styleFor(entry.status);
  const hasTrace = Boolean(entry.traceback);
  const isError = entry.status === "error" || entry.status === "warning";

  async function copyTrace() {
    if (!entry.traceback) return;
    try {
      await navigator.clipboard.writeText(entry.traceback);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // clipboard bị chặn — bỏ qua
    }
  }

  return (
    <li className="leading-relaxed">
      <div className="flex items-start gap-2">
        <span className="text-slate-500 shrink-0 tabular-nums">
          {new Date(entry.timestamp).toLocaleTimeString("vi-VN")}
        </span>

        {/* Badge stage */}
        <span
          className={cn(
            "shrink-0 font-semibold px-1.5 py-0.5 rounded border",
            style.badge
          )}
        >
          [{STAGE_LABEL_VI[entry.stage] ?? entry.stage}]
        </span>

        {/* Message */}
        <span className={cn("flex-1 min-w-0 break-words", style.text)}>
          {entry.message}
        </span>

        {/* Error type badge */}
        {entry.error_type && (
          <span className="shrink-0 font-mono text-[10px] px-1.5 py-0.5 rounded bg-red-500/10 text-red-300 border border-red-500/30">
            {entry.error_type}
          </span>
        )}

        {/* Expand traceback */}
        {hasTrace && (
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="shrink-0 text-slate-400 hover:text-slate-200 transition flex items-center gap-0.5"
            title={expanded ? "Ẩn stack trace" : "Xem stack trace"}
          >
            {expanded ? (
              <ChevronDown className="w-3.5 h-3.5" />
            ) : (
              <ChevronRight className="w-3.5 h-3.5" />
            )}
            <span className="text-[10px] font-mono">
              {expanded ? "ẩn" : "chi tiết"}
            </span>
          </button>
        )}
      </div>

      {/* Stack trace */}
      {expanded && entry.traceback && (
        <div className="mt-1.5 ml-4 rounded-lg border border-red-900/60 bg-red-950/30 overflow-hidden">
          <div className="flex items-center justify-between gap-2 px-2.5 py-1.5 bg-red-950/50 border-b border-red-900/60">
            <span className="inline-flex items-center gap-1.5 text-[10px] font-semibold text-red-300">
              <Terminal className="w-3 h-3" />
              Stack trace
            </span>
            <button
              type="button"
              onClick={copyTrace}
              className="inline-flex items-center gap-1 text-[10px] font-medium text-slate-400 hover:text-slate-200 transition"
            >
              {copied ? (
                <>
                  <Check className="w-3 h-3 text-emerald-400" />
                  Đã copy
                </>
              ) : (
                <>
                  <Copy className="w-3 h-3" />
                  Copy
                </>
              )}
            </button>
          </div>
          <pre className="px-2.5 py-2 text-[10px] leading-relaxed text-red-200/90 overflow-x-auto whitespace-pre-wrap break-all font-mono max-h-64">
            {entry.traceback}
          </pre>
        </div>
      )}

      {/* Hint nếu error mà không có traceback */}
      {isError && !hasTrace && (
        <div className="mt-1 ml-4 text-[10px] text-slate-500 italic">
          Không có stack trace chi tiết cho lỗi này.
        </div>
      )}
    </li>
  );
}

interface ProcessingLogPanelProps {
  logs: ProcessingLogEntry[];
  /** true khi document đang xử lý → hiện chỉ báo Live + tự cuộn xuống cuối */
  live?: boolean;
  /** chiều cao tối đa của vùng log */
  maxHeightClass?: string;
}

/**
 * Panel hiển thị processing logs theo thời gian thực.
 *
 * - Mỗi dòng lỗi có thể mở rộng để xem FULL stack trace (chi tiết lỗi).
 * - Tự cuộn xuống dòng mới nhất khi `live` = true.
 * - Copy stack trace 1 click.
 */
export default function ProcessingLogPanel({
  logs,
  live = false,
  maxHeightClass = "max-h-72",
}: ProcessingLogPanelProps) {
  const scrollRef = useRef<HTMLUListElement | null>(null);
  const [autoScroll, setAutoScroll] = useState(true);

  // Auto-scroll xuống dòng mới nhất khi có log mới (nếu user chưa cuộn lên trên)
  useEffect(() => {
    if (!autoScroll || !scrollRef.current) return;
    scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [logs, autoScroll]);

  // Nếu user cuộn lên → tắt auto-scroll để không giật mình
  function handleScroll() {
    const el = scrollRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
    setAutoScroll(atBottom);
  }

  const errorCount = logs.filter((l) => l.status === "error").length;
  const warningCount = logs.filter((l) => l.status === "warning").length;

  if (logs.length === 0) {
    return (
      <div className="bg-slate-50 border border-dashed border-slate-200 rounded-lg p-4 text-center">
        <p className="text-xs text-slate-500">
          {live
            ? "Đang chờ pipeline ghi log đầu tiên..."
            : "Chưa có log nào."}
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      {/* Header + summary */}
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2">
          <p className="text-xs font-medium text-slate-500 uppercase tracking-wide">
            Processing Logs ({logs.length})
          </p>
          {errorCount > 0 && (
            <span className="inline-flex items-center gap-1 text-[10px] font-semibold px-1.5 py-0.5 rounded bg-red-50 text-red-700 border border-red-200">
              <AlertTriangle className="w-3 h-3" />
              {errorCount} lỗi
            </span>
          )}
          {warningCount > 0 && (
            <span className="inline-flex items-center gap-1 text-[10px] font-semibold px-1.5 py-0.5 rounded bg-amber-50 text-amber-700 border border-amber-200">
              {warningCount} cảnh báo
            </span>
          )}
        </div>

        {live && (
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-blue-600">
            <span className="relative flex h-2 w-2">
              <span className="absolute inline-flex h-full w-full rounded-full bg-blue-400 opacity-75 animate-ping" />
              <span className="relative inline-flex rounded-full h-2 w-2 bg-blue-600" />
            </span>
            Live
          </span>
        )}
      </div>

      {/* Log list */}
      <ul
        ref={scrollRef}
        onScroll={handleScroll}
        className={cn(
          "bg-slate-900 border border-slate-700 rounded-lg p-3 space-y-2 overflow-y-auto font-mono",
          maxHeightClass
        )}
      >
        {logs.map((l, i) => (
          <LogRow
            key={`${l.timestamp}-${i}`}
            entry={l}
            // Mở sẵn traceback cho dòng lỗi cuối cùng → admin thấy ngay lỗi
            defaultOpen={
              l.status === "error" && i === logs.length - 1 && errorCount === 1
            }
          />
        ))}
      </ul>

      {!autoScroll && (
        <button
          type="button"
          onClick={() => {
            setAutoScroll(true);
            if (scrollRef.current) {
              scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
            }
          }}
          className="w-full text-[11px] font-medium text-blue-600 hover:text-blue-700 py-1 transition"
        >
          ↓ Cuộn xuống dòng mới nhất
        </button>
      )}
    </div>
  );
}
