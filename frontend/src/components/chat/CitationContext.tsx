/**
 * CitationContext — Global state cho citation preview panel.
 * Scoped theo `messageId` để tránh va chạm highlight/open giữa các câu trả lời,
 * đồng thời hỗ trợ khôi phục focus khi đóng panel.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { CitationSource } from "../../lib/citation";

export type { CitationSource };

export interface HoveredCitation {
  messageId?: string;
  index: number;
}

interface CitationContextValue {
  active: CitationSource | null;
  hovered: HoveredCitation | null;
  open: (citation: CitationSource, triggerEl?: HTMLElement | null) => void;
  close: (options?: { restoreFocus?: boolean }) => void;
  setHovered: (target: HoveredCitation | null) => void;
}

const CitationContext = createContext<CitationContextValue | null>(null);

export function CitationProvider({
  children,
  initialActive = null,
}: {
  children: ReactNode;
  initialActive?: CitationSource | null;
}) {
  const [active, setActive] = useState<CitationSource | null>(initialActive);
  const [hovered, setHovered] = useState<HoveredCitation | null>(null);
  const triggerElRef = useRef<HTMLElement | null>(null);

  const open = useCallback(
    (citation: CitationSource, triggerEl?: HTMLElement | null) => {
      if (triggerEl && triggerEl instanceof HTMLElement) {
        triggerElRef.current = triggerEl;
      } else if (
        typeof document !== "undefined" &&
        document.activeElement instanceof HTMLElement
      ) {
        const insidePanel = document.activeElement.closest(".citation-preview-panel");
        if (!insidePanel) {
          triggerElRef.current = document.activeElement;
        }
      }
      setActive(citation);
    },
    []
  );

  const close = useCallback((options?: { restoreFocus?: boolean }) => {
    const shouldRestore = options?.restoreFocus !== false;
    const prevTrigger = triggerElRef.current;
    triggerElRef.current = null;
    setActive(null);
    if (shouldRestore && prevTrigger && prevTrigger.isConnected) {
      if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
        window.requestAnimationFrame(() => {
          if (prevTrigger.isConnected) {
            prevTrigger.focus();
          }
        });
      } else {
        prevTrigger.focus();
      }
    }
  }, []);

  // Lắng nghe global event (legacy fallback + đóng khi đổi hội thoại)
  useEffect(() => {
    const onOpen = (e: Event) => {
      const detail = (e as CustomEvent<CitationSource>).detail;
      if (detail) open(detail);
    };
    const onClose = (e: Event) => {
      const detail = (e as CustomEvent<{ restoreFocus?: boolean } | undefined>).detail;
      close({ restoreFocus: detail?.restoreFocus ?? false });
    };
    window.addEventListener("open-citation", onOpen as EventListener);
    window.addEventListener("close-citation", onClose as EventListener);
    return () => {
      window.removeEventListener("open-citation", onOpen as EventListener);
      window.removeEventListener("close-citation", onClose as EventListener);
    };
  }, [open, close]);

  // ESC để đóng panel và khôi phục focus
  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        close({ restoreFocus: true });
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [active, close]);

  const value = useMemo(
    () => ({ active, hovered, open, close, setHovered }),
    [active, hovered, open, close]
  );

  return (
    <CitationContext.Provider value={value}>
      {children}
    </CitationContext.Provider>
  );
}

export function useCitation() {
  const ctx = useContext(CitationContext);
  if (!ctx) {
    throw new Error("useCitation must be used within CitationProvider");
  }
  return ctx;
}
