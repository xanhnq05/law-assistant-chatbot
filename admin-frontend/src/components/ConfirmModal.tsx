import { useId, useRef } from "react";
import { AlertTriangle } from "lucide-react";

import Modal from "@/components/Modal";

interface ConfirmModalProps {
  open: boolean;
  title: string;
  /** Body của modal — có thể là string hoặc ReactNode cho nội dung phức tạp. */
  children?: React.ReactNode;
  /** Giữ lại để tương thích ngược với callers cũ; nếu có children thì ưu tiên children. */
  message?: React.ReactNode;
  confirmText?: string;
  cancelText?: string;
  /** Label hiển thị trên nút confirm khi loading=true. */
  loadingText?: string;
  /** Tone — destructive sẽ hiển thị icon đỏ + button đỏ. */
  tone?: "destructive" | "default";
  /** Nút ưu tiên focus khi mở modal (destructive mặc định focus nút Hủy). */
  initialFocus?: "cancel" | "confirm";
  loading?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}

/**
 * Modal xác nhận hành động (xoá, đăng xuất, hủy, v.v.).
 * - Destructive tone: icon đỏ, button confirm đỏ, mặc định focus nút Hủy.
 * - Loading: button confirm & cancel disabled + spinner, khóa Escape/backdrop.
 */
export default function ConfirmModal({
  open,
  title,
  children,
  message,
  confirmText = "Xác nhận",
  cancelText = "Hủy",
  loadingText = "Đang xử lý...",
  tone = "default",
  initialFocus,
  loading = false,
  onConfirm,
  onClose,
}: ConfirmModalProps) {
  const bodyId = useId();
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);
  const confirmBtnRef = useRef<HTMLButtonElement | null>(null);

  const isDestructive = tone === "destructive";
  const body = children ?? message;
  const effectiveInitialFocus =
    initialFocus ?? (isDestructive ? "cancel" : "cancel");

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!loading) onClose();
      }}
      closeDisabled={loading}
      title={title}
      describedById={bodyId}
      initialFocusRef={
        effectiveInitialFocus === "confirm" ? confirmBtnRef : cancelBtnRef
      }
      maxWidthClass="max-w-md"
      footer={
        <div className="flex items-center justify-end gap-3 flex-wrap">
          <button
            ref={cancelBtnRef}
            type="button"
            onClick={() => {
              if (!loading) onClose();
            }}
            disabled={loading}
            className="px-4 py-2 rounded-lg border border-slate-200 bg-white text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-1 transition"
          >
            {cancelText}
          </button>
          <button
            ref={confirmBtnRef}
            type="button"
            onClick={() => {
              if (!loading) onConfirm();
            }}
            disabled={loading}
            className={`inline-flex items-center gap-2 px-5 py-2 rounded-lg text-white text-sm font-semibold shadow-sm disabled:opacity-50 disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-1 transition ${
              isDestructive
                ? "bg-red-600 hover:bg-red-700 focus-visible:ring-red-500"
                : "bg-blue-600 hover:bg-blue-700 focus-visible:ring-blue-500"
            }`}
          >
            {loading && (
              <span className="w-4 h-4 border-2 border-white/40 border-t-white rounded-full animate-spin" />
            )}
            {loading ? loadingText : confirmText}
          </button>
        </div>
      }
    >
      <div id={bodyId} className="flex items-start gap-4">
        {isDestructive && (
          <div className="shrink-0 w-10 h-10 rounded-full bg-red-100 text-red-600 flex items-center justify-center">
            <AlertTriangle className="w-5 h-5" />
          </div>
        )}
        <div className="flex-1 min-w-0 text-sm text-slate-700 leading-relaxed break-words">
          {body}
        </div>
      </div>
    </Modal>
  );
}
