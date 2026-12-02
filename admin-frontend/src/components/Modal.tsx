import { useEffect, useId, useRef, type RefObject } from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

// Track open modal stack so Escape, Tab focus trap, and body scroll lock
// stay consistent across nested/simultaneously-closing modals
const openModalStack: symbol[] = [];
let savedBodyOverflow: string | null = null;

interface ModalProps {
  open: boolean;
  onClose: () => void;
  title?: string;
  description?: string;
  children: React.ReactNode;
  /** Optional max-width class (default: max-w-3xl) */
  maxWidthClass?: string;
  /** Hide the built-in header (when consumer wants full custom layout) */
  hideHeader?: boolean;
  /** Footer (action buttons) */
  footer?: React.ReactNode;
  /** Prevent closing via Escape, backdrop click, or close button (e.g. while pending) */
  closeDisabled?: boolean;
  /** Preferred element to receive focus when the modal opens */
  initialFocusRef?: RefObject<HTMLElement | null>;
  /** Fallback element to receive focus on close if the original trigger unmounted */
  returnFocusRef?: RefObject<HTMLElement | null>;
  /** Optional custom aria-describedby id (overrides built-in description id) */
  describedById?: string;
}

/**
 * Light-theme modal with backdrop, ESC + click-outside to close,
 * focus trap (Tab/Shift+Tab), initial focus, and focus restoration.
 */
export default function Modal({
  open,
  onClose,
  title,
  description,
  children,
  maxWidthClass = "max-w-3xl",
  hideHeader = false,
  footer,
  closeDisabled = false,
  initialFocusRef,
  returnFocusRef,
  describedById,
}: ModalProps) {
  const titleId = useId();
  const descId = useId();
  const stackTokenRef = useRef<symbol | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const wasOpenRef = useRef(false);

  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  const closeDisabledRef = useRef(closeDisabled);
  useEffect(() => {
    closeDisabledRef.current = closeDisabled;
  }, [closeDisabled]);

  // Initial focus + focus restoration when open toggles
  useEffect(() => {
    if (open && !wasOpenRef.current) {
      wasOpenRef.current = true;
      previousFocusRef.current =
        document.activeElement instanceof HTMLElement &&
        document.activeElement !== document.body &&
        document.activeElement !== document.documentElement
          ? document.activeElement
          : null;
      const target =
        initialFocusRef?.current ??
        dialogRef.current?.querySelector<HTMLElement>(FOCUSABLE_SELECTOR) ??
        dialogRef.current;
      target?.focus();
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
  }, [open, initialFocusRef, returnFocusRef]);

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

  // Register on modal stack + lock body scroll + ESC/Tab handling (topmost modal only)
  useEffect(() => {
    if (!open) return;
    const token = Symbol("modal");
    stackTokenRef.current = token;
    if (openModalStack.length === 0) {
      savedBodyOverflow = document.body.style.overflow;
      document.body.style.overflow = "hidden";
    }
    openModalStack.push(token);

    const handler = (e: KeyboardEvent) => {
      if (openModalStack[openModalStack.length - 1] !== token) return;

      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        if (!closeDisabledRef.current) {
          onCloseRef.current();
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
    window.addEventListener("keydown", handler, true);
    return () => {
      window.removeEventListener("keydown", handler, true);
      const idx = openModalStack.lastIndexOf(token);
      if (idx !== -1) openModalStack.splice(idx, 1);
      if (stackTokenRef.current === token) stackTokenRef.current = null;
      if (openModalStack.length === 0) {
        document.body.style.overflow = savedBodyOverflow ?? "";
        savedBodyOverflow = null;
      }
    };
  }, [open]);

  if (!open) return null;

  const ariaLabelledBy = !hideHeader && title ? titleId : undefined;
  const ariaDescribedBy =
    describedById ?? (!hideHeader && description ? descId : undefined);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center px-4 py-6 bg-slate-900/40 backdrop-blur-sm"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !closeDisabled) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={ariaLabelledBy}
        aria-describedby={ariaDescribedBy}
        tabIndex={-1}
        className={cn(
          "w-full bg-white rounded-2xl shadow-card-lg border border-slate-200 max-h-[90vh] flex flex-col outline-none",
          maxWidthClass
        )}
        onMouseDown={(e) => e.stopPropagation()}
      >
        {!hideHeader && (title || description) && (
          <div className="flex items-start justify-between gap-4 px-6 pt-5 pb-4 border-b border-slate-100">
            <div className="min-w-0">
              {title && (
                <h2
                  id={titleId}
                  className="text-lg font-semibold text-slate-900 break-words"
                >
                  {title}
                </h2>
              )}
              {description && (
                <p id={descId} className="mt-1 text-sm text-slate-500">
                  {description}
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={() => {
                if (!closeDisabled) onClose();
              }}
              disabled={closeDisabled}
              className="shrink-0 rounded-lg p-1.5 text-slate-400 hover:text-slate-700 hover:bg-slate-100 disabled:opacity-50 disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 transition"
              aria-label="Đóng"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        )}

        <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>

        {footer && (
          <div className="px-6 py-4 border-t border-slate-100 bg-slate-50/60 rounded-b-2xl">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}
