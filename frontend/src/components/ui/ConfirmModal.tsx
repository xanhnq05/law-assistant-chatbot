import { useEffect, useId, useRef, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { AlertTriangle, X } from "lucide-react";

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export interface ConfirmModalProps {
  open: boolean;
  title: string;
  description: ReactNode;
  cancelLabel?: string;
  confirmLabel?: string;
  variant?: "default" | "destructive";
  pending?: boolean;
  pendingLabel?: string;
  onConfirm: () => void;
  onCancel: () => void;
  /** Optional fallback element to restore focus to if the original trigger unmounted. */
  returnFocusRef?: RefObject<HTMLElement | null>;
}

/**
 * Reusable confirmation modal for User Frontend (dark navy + gold theme).
 * - Dialog semantics (`role="dialog"`, `aria-modal="true"`, labelledby/describedby).
 * - Focus trap (Tab / Shift+Tab), Escape to close, focus restore on close.
 * - Destructive actions focus Cancel first to prevent accidental confirmation.
 * - Blocks backdrop/Escape/double-click dismissal while `pending` is true.
 */
export default function ConfirmModal({
  open,
  title,
  description,
  cancelLabel = "Hủy",
  confirmLabel = "Xác nhận",
  variant = "default",
  pending = false,
  pendingLabel = "Đang xử lý...",
  onConfirm,
  onCancel,
  returnFocusRef,
}: ConfirmModalProps) {
  const titleId = useId();
  const descId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);
  const confirmBtnRef = useRef<HTMLButtonElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const wasOpenRef = useRef(false);

  const onCancelRef = useRef(onCancel);
  useEffect(() => {
    onCancelRef.current = onCancel;
  }, [onCancel]);

  const pendingRef = useRef(pending);
  useEffect(() => {
    pendingRef.current = pending;
  }, [pending]);

  const isDestructive = variant === "destructive";

  // Initial focus + focus restoration when open state transitions
  useEffect(() => {
    if (open && !wasOpenRef.current) {
      wasOpenRef.current = true;
      previousFocusRef.current =
        document.activeElement instanceof HTMLElement &&
        document.activeElement !== document.body &&
        document.activeElement !== document.documentElement
          ? document.activeElement
          : null;
      const target = isDestructive
        ? cancelBtnRef.current
        : (cancelBtnRef.current ?? confirmBtnRef.current);
      if (target) {
        target.focus();
      } else {
        dialogRef.current?.focus();
      }
    } else if (!open && wasOpenRef.current) {
      wasOpenRef.current = false;
      const prev = previousFocusRef.current;
      previousFocusRef.current = null;
      if (prev && prev.isConnected) {
        prev.focus();
      } else if (returnFocusRef?.current && returnFocusRef.current.isConnected) {
        returnFocusRef.current.focus();
      }
    }
  }, [open, isDestructive, returnFocusRef]);

  // Restore focus if unmounted while open
  useEffect(() => {
    const fallbackEl = returnFocusRef?.current ?? null;
    return () => {
      if (!wasOpenRef.current) return;
      wasOpenRef.current = false;
      const prev = previousFocusRef.current;
      previousFocusRef.current = null;
      if (prev && prev.isConnected) {
        prev.focus();
      } else if (fallbackEl && fallbackEl.isConnected) {
        fallbackEl.focus();
      }
    };
  }, [returnFocusRef]);

  // Lock body scroll while open
  useEffect(() => {
    if (!open) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [open]);

  // Capture-phase keyboard handling: Escape + Tab focus trap
  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        if (!pendingRef.current) {
          onCancelRef.current();
        }
        return;
      }

      if (e.key === "Tab") {
        const dialog = dialogRef.current;
        if (!dialog) return;
        const focusables = Array.from(
          dialog.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
        ).filter((el) => el.offsetParent !== null);

        if (focusables.length === 0) {
          e.preventDefault();
          dialog.focus();
          return;
        }

        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement;

        if (!dialog.contains(active)) {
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
    return () => window.removeEventListener("keydown", handleKeyDown, true);
  }, [open]);

  if (!open) return null;

  const modalNode = (
    <div
      className="confirm-modal-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !pending) {
          onCancel();
        }
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        tabIndex={-1}
        className="confirm-modal-dialog"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="confirm-modal-header">
          <div className="confirm-modal-title-wrap">
            {isDestructive && (
              <span className="confirm-modal-icon destructive" aria-hidden="true">
                <AlertTriangle width={18} height={18} />
              </span>
            )}
            <h2 id={titleId} className="confirm-modal-title">
              {title}
            </h2>
          </div>
          <button
            type="button"
            className="confirm-modal-close"
            onClick={() => {
              if (!pending) onCancel();
            }}
            disabled={pending}
            aria-label="Đóng"
          >
            <X width={18} height={18} />
          </button>
        </div>

        <div id={descId} className="confirm-modal-body">
          {description}
        </div>

        <div className="confirm-modal-footer">
          <button
            ref={cancelBtnRef}
            type="button"
            className="confirm-modal-btn secondary"
            onClick={() => {
              if (!pending) onCancel();
            }}
            disabled={pending}
          >
            {cancelLabel}
          </button>
          <button
            ref={confirmBtnRef}
            type="button"
            className={`confirm-modal-btn ${isDestructive ? "destructive" : "primary"}`}
            onClick={() => {
              if (!pending) onConfirm();
            }}
            disabled={pending}
          >
            {pending && <span className="confirm-modal-spinner" aria-hidden="true" />}
            <span>{pending ? pendingLabel : confirmLabel}</span>
          </button>
        </div>
      </div>
    </div>
  );

  return createPortal(modalNode, document.body);
}
